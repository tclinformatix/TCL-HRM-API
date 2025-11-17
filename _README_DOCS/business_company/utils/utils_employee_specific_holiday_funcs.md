# EmployeeSpecificHolidayUtil - Quick Reference

## Overview
Utility class for managing employee-specific holidays with permission-based filtering.

---

## Constructor

```python
util = EmployeeSpecificHolidayUtil(request)
```

---

## Methods

### 1. `get_allowed_data(request)`
Returns companies and locations accessible to the current user.

**Returns:** `(companies, locations)` tuple

---

### 2. `fetch_utils()`
Fetches dropdown data for forms (employees, companies, locations, departments, designations).

**Returns:**
```python
{
    'employees': [...],
    'companies': [...],
    'locations': [...],
    'departments': [...],
    'designations': [...]
}
```

**Usage:**
```python
utils_data = util.fetch_utils()
```

---

### 3. `fetch_all_employee_specific_holidays()`
Gets all employee-specific holidays with optional filtering.

**Query Parameters:**
- `company_id` - Filter by company
- `employee_id` - Filter by employee

**Returns:** List of holiday records

**Usage:**
```python
holidays = util.fetch_all_employee_specific_holidays()
```

---

### 4. `create_employee_specific_holidays()`
Creates a new employee-specific holiday.

**Request Data:**
```python
{
    'employee': 'employee_uuid',
    'holiday_days': 'monday,friday',  # comma-separated, lowercase
    'holiday_name': 'Custom Weekend',
    'start_date': '2025-01-01',
    'end_date': '2025-12-31',
    'description': 'Optional description'
}
```

**Returns:** Created holiday data or error

---

### 5. `update_employee_specific_holidays(pk)`
Updates an existing holiday (partial update supported).

**Parameters:**
- `pk` - Holiday ID

**Request Data:** Any fields to update

**Returns:** Updated holiday data or error

---

### 6. `delete_employee_specific_holidays(pk)`
Deletes a holiday record.

**Parameters:**
- `pk` - Holiday ID

**Returns:**
```python
{'success': 'deleted'}
```

---

### 7. `bulk_update_employee_specific_holidays()`
Create or update multiple holidays at once.

**Request Data:**
```python
{
    'employees': [
        {
            'employee': 'uuid_1',
            'holiday_days': 'monday,friday',
            'holiday_name': 'Schedule 1',
            ...
        },
        {
            'employee': 'uuid_2',
            'holiday_days': 'wednesday',
            'holiday_name': 'Schedule 2',
            ...
        }
    ]
}
```

**Returns:**
```python
{
    'success': [...],
    'errors': [...],
    'total_processed': 10,
    'successful': 8,
    'failed': 2
}
```

---

## Static Methods

### 8. `remove_employee_with_specific_holiday(employee_list, attendance_date)`
Filters out employees who have a holiday on the given date.

**Parameters:**
- `employee_list` - QuerySet or list of employees
- `attendance_date` - Date to check

**Returns:** Filtered employee list/queryset

**Usage:**
```python
from datetime import date

working_employees = EmployeeSpecificHolidayUtil.remove_employee_with_specific_holiday(
    all_employees,
    date(2025, 11, 17)
)
```

---

### 9. `employee_has_specific_holiday(employee, attendance_date)`
Checks if an employee has a holiday on a specific date.

**Parameters:**
- `employee` - Employee object
- `attendance_date` - Date to check

**Returns:** `True` or `False`

**Usage:**
```python
from datetime import date

has_holiday = EmployeeSpecificHolidayUtil.employee_has_specific_holiday(
    employee,
    date(2025, 11, 17)
)
```

---

## Quick Examples

### Create Holiday
```python
util = EmployeeSpecificHolidayUtil(request)
result = util.create_employee_specific_holidays()
```

### Get All Holidays
```python
util = EmployeeSpecificHolidayUtil(request)
holidays = util.fetch_all_employee_specific_holidays()
```

### Update Holiday
```python
util = EmployeeSpecificHolidayUtil(request)
result = util.update_employee_specific_holidays(pk='holiday_uuid')
```

### Delete Holiday
```python
util = EmployeeSpecificHolidayUtil(request)
result = util.delete_employee_specific_holidays(pk='holiday_uuid')
```

### Bulk Update
```python
util = EmployeeSpecificHolidayUtil(request)
result = util.bulk_update_employee_specific_holidays()
```

### Check Holiday Before Attendance
```python
if EmployeeSpecificHolidayUtil.employee_has_specific_holiday(employee, date):
    # Skip attendance
    pass
else:
    # Process attendance
    mark_attendance(employee, date)
```

---

## Important Notes

1. **Holiday Days Format:** Always use lowercase, comma-separated: `'monday,wednesday,friday'`
2. **Date Format:** Use `YYYY-MM-DD` format
3. **Access Control:** All methods automatically filter by user permissions
4. **Static Methods:** Can be called without creating an instance
5. **Bulk Operations:** Non-atomic - some may succeed while others fail

---

## Common Errors

| Error | Solution |
|-------|----------|
| `Employee ID is required` | Include `employee` field in request |
| `No employee data provided` | Include `employees` array in bulk update |
| `Invalid day name` | Use lowercase day names: monday, tuesday, etc. |
| `Employee matching query does not exist` | Verify employee UUID is correct |