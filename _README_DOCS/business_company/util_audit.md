# AuditLogMixin - Quick Reference

## Overview
Mixin class to add automatic audit logging to Django ViewSets. Tracks all CRUD operations with user details, timestamps, and changes.

---

## Usage

```python
from service_leave_management.audit_utils import AuditLogMixin

class MyViewSet(AuditLogMixin, viewsets.ModelViewSet):
    # Your viewset code
    pass
```

---

## Methods

### 1. `log_action(request, action, model_name, record_id, changes=None)`
Main method to log CRUD operations.

**Parameters:**
- `request` - HTTP request object
- `action` - Action type: `'CREATE'`, `'READ'`, `'UPDATE'`, `'DELETE'`
- `model_name` - Name of the model (e.g., `'Holiday'`, `'Employee'`)
- `record_id` - ID of the record being operated on
- `changes` - Dictionary of changes made (optional)

**Usage:**
```python
# Log a CREATE action
self.log_action(
    request=request,
    action='CREATE',
    model_name='Holiday',
    record_id=holiday.id,
    changes={'name': 'New Year', 'date': '2025-01-01'}
)

# Log an UPDATE action
self.log_action(
    request=request,
    action='UPDATE',
    model_name='Holiday',
    record_id=holiday.id,
    changes={'old': old_data, 'new': new_data}
)

# Log a DELETE action
self.log_action(
    request=request,
    action='DELETE',
    model_name='Holiday',
    record_id=holiday.id,
    changes={'deleted_data': old_data}
)

# Log a READ action
self.log_action(
    request=request,
    action='READ',
    model_name='Holiday',
    record_id=None,
    changes={'query_params': request.query_params.dict()}
)
```

**What Gets Logged:**
- User who performed the action
- IP address
- User agent (browser/client info)
- Timestamp
- Action type
- Model name
- Record ID
- Changes made

---

### 2. `make_json_serializable(data)`
Converts Django objects to JSON-serializable format.

**Handles:**
- `Decimal` → String
- `date`, `datetime` → ISO format string
- `time` → ISO format string
- `UUID` → String
- `File` uploads → File metadata
- `Country` → String
- Django models → Model identifier string

**Usage:**
```python
data = {
    'price': Decimal('99.99'),
    'date': date(2025, 1, 1),
    'id': UUID('550e8400-e29b-41d4-a716-446655440000')
}

serializable_data = self.make_json_serializable(data)
# Result: {'price': '99.99', 'date': '2025-01-01', 'id': '550e8400-...'}
```

---

### 3. `_get_changes(old_data, new_data)`
Compares old and new data to identify what changed.

**Parameters:**
- `old_data` - Dictionary of old values
- `new_data` - Dictionary of new values

**Returns:**
```python
{
    'field_name': {
        'old': 'old_value',
        'new': 'new_value'
    }
}
```

**Usage:**
```python
old_data = {'name': 'Old Name', 'status': 'active'}
new_data = {'name': 'New Name', 'status': 'active'}

changes = self._get_changes(old_data, new_data)
# Result: {'name': {'old': 'Old Name', 'new': 'New Name'}}
```

**Automatically Skips:**
- `id` field
- `created_at` field
- `updated_at` field

---

## Complete Example

### In a ViewSet

```python
from rest_framework import viewsets
from .models import Holiday
from .serializers import HolidaySerializer
from service_leave_management.audit_utils import AuditLogMixin

class HolidayViewSet(AuditLogMixin, viewsets.ModelViewSet):
    queryset = Holiday.objects.all()
    serializer_class = HolidaySerializer

    def create(self, request, *args, **kwargs):
        # Create the holiday
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        holiday = serializer.save()

        # Log the action
        self.log_action(
            request=request,
            action='CREATE',
            model_name='Holiday',
            record_id=holiday.id,
            changes=serializer.data
        )

        return Response(serializer.data, status=201)

    def update(self, request, *args, **kwargs):
        instance = self.get_object()
        
        # Store old data
        old_data = HolidaySerializer(instance).data

        # Update the holiday
        serializer = self.get_serializer(instance, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        serializer.save()

        # Get changes
        changes = self._get_changes(old_data, serializer.data)

        # Log the action
        self.log_action(
            request=request,
            action='UPDATE',
            model_name='Holiday',
            record_id=instance.id,
            changes=changes
        )

        return Response(serializer.data)

    def destroy(self, request, *args, **kwargs):
        instance = self.get_object()
        old_data = HolidaySerializer(instance).data

        # Delete the holiday
        instance.delete()

        # Log the action
        self.log_action(
            request=request,
            action='DELETE',
            model_name='Holiday',
            record_id=instance.id,
            changes={'deleted_data': old_data}
        )

        return Response(status=204)
```

---

## Action Types

| Action | Description | When to Use |
|--------|-------------|-------------|
| `CREATE` | Record created | After successful creation |
| `READ` | Record(s) viewed | After list/retrieve operations |
| `UPDATE` | Record modified | After successful update |
| `DELETE` | Record removed | After successful deletion |

---

## Logged Data Structure

Each audit log entry contains:

```python
{
    'user': User object,
    'action': 'CREATE',
    'model_name': 'Holiday',
    'record_id': 'uuid-string',
    'timestamp': datetime,
    'ip_address': '192.168.1.1',
    'user_agent': 'Mozilla/5.0...',
    'changes': {
        # Your change data
    }
}
```

---

## File Upload Handling

When logging file uploads, the mixin converts file objects to metadata:

```python
# File data is converted to:
{
    'filename': 'document.pdf',
    'size': 1024000,
    'content_type': 'application/pdf',
    'file_uploaded': True
}
```

---

## Error Handling

The mixin catches all logging errors and prints them without failing the main operation:

```python
try:
    # Create audit log
except Exception as e:
    print(f"Failed to create audit log: {str(e)}")
    # Main operation continues
```

This ensures audit logging failures don't break your application.

---

## Best Practices

1. **Always log after successful operations:**
   ```python
   # ✅ CORRECT
   holiday = serializer.save()
   self.log_action(...)
   
   # ❌ INCORRECT
   self.log_action(...)
   holiday = serializer.save()  # Might fail
   ```

2. **Include meaningful change data:**
   ```python
   # ✅ CORRECT
   changes = {'name': 'New Year', 'date': '2025-01-01'}
   
   # ❌ NOT HELPFUL
   changes = {}
   ```

3. **Use appropriate action types:**
   ```python
   # ✅ CORRECT
   self.log_action(request, 'CREATE', ...)  # For new records
   self.log_action(request, 'UPDATE', ...)  # For modifications
   
   # ❌ INCORRECT
   self.log_action(request, 'CREATE', ...)  # For updates
   ```

4. **Track changes on updates:**
   ```python
   # ✅ CORRECT
   old_data = serializer.data
   # ... perform update ...
   new_data = serializer.data
   changes = self._get_changes(old_data, new_data)
   self.log_action(request, 'UPDATE', model, id, changes)
   ```

---

## Common Use Cases

### Log List Views
```python
def list(self, request, *args, **kwargs):
    queryset = self.filter_queryset(self.get_queryset())
    
    self.log_action(
        request=request,
        action='READ',
        model_name='Holiday',
        record_id=None,
        changes={'total_records': queryset.count()}
    )
    
    return Response(...)
```

### Log Bulk Operations
```python
def bulk_delete(self, request):
    ids = request.data.get('ids', [])
    deleted = MyModel.objects.filter(id__in=ids).delete()
    
    self.log_action(
        request=request,
        action='DELETE',
        model_name='MyModel',
        record_id=None,
        changes={'deleted_count': deleted[0], 'ids': ids}
    )
```

### Log Custom Actions
```python
@action(detail=True, methods=['post'])
def approve(self, request, pk=None):
    instance = self.get_object()
    instance.status = 'approved'
    instance.save()
    
    self.log_action(
        request=request,
        action='UPDATE',
        model_name='LeaveRequest',
        record_id=instance.id,
        changes={'status': {'old': 'pending', 'new': 'approved'}}
    )
```

---

## Notes

- Audit logs are stored in the `CRUDLog` model
- Logging failures don't break main operations
- All Django data types are automatically converted to JSON-serializable format
- IP address and user agent are automatically captured
- Works with both authenticated and anonymous users