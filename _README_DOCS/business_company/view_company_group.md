# Company Group & Relationship API - Quick Reference

## Overview
Two ViewSets for managing company groups and inter-company relationships with full CRUD operations and audit logging.

---

## CompanyGroupViewSet

### 1. Fetch All Company Groups
**Endpoint:** `GET /fetch-all`  
**Permission:** `company.view` OR `company-group.view`

**Response:**
```json
[
    {
        "id": "uuid",
        "name": "Group Name",
        "logo": "url",
        "big_logo": "url",
        "small_logo": "url",
        "favicon": "url",
        ...
    }
]
```

---

### 2. Fetch Single Company Group
**Endpoint:** `GET /{pk}/fetch-company-group`  
**Permission:** `restricted.view`

**Response:**
```json
{
    "id": "uuid",
    "name": "Group Name",
    ...
}
```

**Error (404):**
```json
{
    "error": "Company Group not found"
}
```

---

### 3. Create Company Group
**Endpoint:** `POST /create`  
**Permission:** `company-group.create`

**Request:**
```json
{
    "name": "New Group",
    "logo": "file",
    "big_logo": "file",
    "small_logo": "file",
    "favicon": "file"
}
```

**Success (201):**
```json
{
    "id": "uuid",
    "name": "New Group",
    ...
}
```

**Error (400):**
```json
{
    "error": "Duplicate Company Group name exists"
}
```

---

### 4. Update Company Group
**Endpoint:** `PUT /{pk}/update`  
**Permission:** `company-group.update`

**Request:** Any fields to update

**Success (200):**
```json
{
    "id": "uuid",
    "name": "Updated Name",
    ...
}
```

---

### 5. Delete Company Group
**Endpoint:** `DELETE /{pk}/delete`  
**Permission:** `company-group.delete`

**Success (204):**
```json
{
    "message": "Company Group deleted successfully"
}
```

**Features:**
- Automatically deletes associated logo files
- Removes: logo, big_logo, small_logo, favicon

---

## CompanyRelationshipViewSet

### 1. Fetch All Relationships
**Endpoint:** `GET /fetch-all`  
**Permission:** `company-relationship.view`

**Response:**
```json
[
    {
        "id": "uuid",
        "from_company": "company_uuid",
        "to_company": "company_uuid",
        "relationship_type": "PARENT",
        "created_at": "2025-01-01T00:00:00Z",
        ...
    }
]
```

**Note:** Automatically filters by user's accessible companies

---

### 2. Fetch Single Relationship
**Endpoint:** `GET /{pk}/fetch-relationship`  
**Permission:** `restricted.view`

**Response:**
```json
{
    "id": "uuid",
    "from_company": "company_uuid",
    "to_company": "company_uuid",
    "relationship_type": "PARENT"
}
```

---

### 3. Create Relationship
**Endpoint:** `POST /create`  
**Permission:** `company-relationship.create`

**Request:**
```json
{
    "from_company": "company_uuid_1",
    "to_company": "company_uuid_2",
    "relationship_type": "PARENT"
}
```

**Success (201):**
```json
{
    "id": "uuid",
    "from_company": "company_uuid_1",
    "to_company": "company_uuid_2",
    "relationship_type": "PARENT"
}
```

**Error (400):**
```json
{
    "error": "Duplicate relationship exists",
    "detail": "A relationship of this type already exists between these companies"
}
```

---

### 4. Update Relationship
**Endpoint:** `PUT /{pk}/update`  
**Permission:** `company-relationship.update`

**Request:**
```json
{
    "relationship_type": "SUBSIDIARY"
}
```

---

### 5. Delete Relationship
**Endpoint:** `DELETE /{pk}/delete`  
**Permission:** `company-relationship.delete`

**Success (204):**
```json
{
    "message": "Relationship deleted successfully"
}
```

---

### 6. Fetch by Company (Both Directions)
**Endpoint:** `GET /by-company/{company_id}`  
**Permission:** `restricted.view`

**Description:** Gets all relationships where company is either source or destination

**Response:**
```json
[
    {
        "id": "uuid",
        "from_company": "company_uuid",
        "to_company": "other_uuid",
        "relationship_type": "PARENT"
    },
    {
        "id": "uuid",
        "from_company": "other_uuid",
        "to_company": "company_uuid",
        "relationship_type": "SUBSIDIARY"
    }
]
```

---

### 7. Fetch From Company
**Endpoint:** `GET /from-company/{company_id}`  
**Permission:** `restricted.view`

**Description:** Gets relationships where specified company is the source

**Response:**
```json
[
    {
        "id": "uuid",
        "from_company": "company_uuid",
        "to_company": "other_uuid",
        "relationship_type": "PARENT"
    }
]
```

---

### 8. Fetch To Company
**Endpoint:** `GET /to-company/{company_id}`  
**Permission:** `restricted.view`

**Description:** Gets relationships where specified company is the destination

**Response:**
```json
[
    {
        "id": "uuid",
        "from_company": "other_uuid",
        "to_company": "company_uuid",
        "relationship_type": "SUBSIDIARY"
    }
]
```

---

### 9. Fetch by Type
**Endpoint:** `GET /by-type/{relationship_type}`  
**Permission:** `restricted.view`

**Description:** Gets all relationships of specific type

**Example:** `GET /by-type/parent`

**Response:**
```json
[
    {
        "id": "uuid",
        "from_company": "uuid1",
        "to_company": "uuid2",
        "relationship_type": "PARENT"
    }
]
```

---

### 10. Check Relationship Exists
**Endpoint:** `POST /check-exists`  
**Permission:** `restricted.view`

**Request:**
```json
{
    "from_company": "company_uuid_1",
    "to_company": "company_uuid_2",
    "relationship_type": "PARENT"  // Optional
}
```

**Response:**
```json
{
    "exists": true,
    "count": 1,
    "relationships": [
        {
            "id": "uuid",
            "from_company": "company_uuid_1",
            "to_company": "company_uuid_2",
            "relationship_type": "PARENT"
        }
    ]
}
```

**Error (400):**
```json
{
    "error": "Both from_company and to_company are required"
}
```

---

## Relationship Types

Common relationship types:
- `PARENT` - Parent company
- `SUBSIDIARY` - Subsidiary company
- `PARTNER` - Partner company
- `VENDOR` - Vendor relationship
- `CLIENT` - Client relationship

*(Check your model for exact types available)*

---

## Usage Examples

### Create Company Group
```python
POST /api/company-groups/create
Content-Type: application/json

{
    "name": "Tech Holdings Group",
    "description": "Main technology holding company"
}
```

---

### Create Parent-Subsidiary Relationship
```python
POST /api/company-relationships/create
Content-Type: application/json

{
    "from_company": "parent-company-uuid",
    "to_company": "subsidiary-company-uuid",
    "relationship_type": "PARENT"
}
```

---

### Check if Companies are Related
```python
POST /api/company-relationships/check-exists
Content-Type: application/json

{
    "from_company": "company-uuid-1",
    "to_company": "company-uuid-2"
}
```

---

### Get All Relationships for a Company
```python
GET /api/company-relationships/by-company/550e8400-e29b-41d4-a716-446655440000
```

---

### Update Relationship Type
```python
PUT /api/company-relationships/{relationship_id}/update
Content-Type: application/json

{
    "relationship_type": "PARTNER"
}
```

---

## Features

### CompanyGroupViewSet
✅ Full CRUD operations  
✅ Automatic file cleanup on delete  
✅ Duplicate name prevention  
✅ Audit logging for all operations  

### CompanyRelationshipViewSet
✅ Full CRUD operations  
✅ Bidirectional relationship queries  
✅ Filter by company, type, or direction  
✅ Relationship existence checking  
✅ Duplicate prevention  
✅ Permission-based filtering  
✅ Audit logging for all operations  

---

## Transaction Safety

Both ViewSets use `transaction.atomic()` for:
- Create operations
- Update operations
- Delete operations

This ensures database consistency and rollback on errors.

---

## Audit Logging

All operations are automatically logged with:
- User who performed action
- Timestamp
- IP address
- User agent
- Changes made

**Actions Logged:**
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
    "detail": "Additional details"
}
```

### 404 Not Found
```json
{
    "error": "Resource not found"
}
```

### 400 Duplicate
```json
{
    "error": "Duplicate Company Group name exists"
}
// or
{
    "error": "Duplicate relationship exists",
    "detail": "A relationship of this type already exists between these companies"
}
```

---

## Best Practices

1. **Check existence before creating:**
   ```python
   # Use check-exists endpoint first
   POST /check-exists
   # Then create if doesn't exist
   POST /create
   ```

2. **Use specific queries when possible:**
   ```python
   # ✅ BETTER - More specific
   GET /from-company/{id}
   
   # ❌ LESS EFFICIENT - Gets more data
   GET /by-company/{id}
   ```

3. **Handle duplicate errors:**
   ```python
   try:
       # Create relationship
   except IntegrityError:
       # Handle duplicate
   ```

4. **Clean up files on delete:**
   - CompanyGroup delete automatically removes logo files
   - No manual cleanup needed

---

## Notes

- All endpoints require authentication (`IsAuthenticated`)
- Permissions are enforced via `@require_permission` decorator
- CompanyRelationship queries automatically filter by user's accessible companies
- All timestamps are in ISO format with timezone
- File uploads handled for company group logos