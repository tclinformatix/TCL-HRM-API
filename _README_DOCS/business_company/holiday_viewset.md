# Holiday Management API Documentation

## Overview

This module provides comprehensive API endpoints for managing company holidays in a Django REST Framework application. It includes two main viewsets:

1. **HolidayViewset**: Manages company-wide holidays with support for recurring and non-recurring holidays
2. **EmployeeSpecificHolidayViewset**: Manages employee-specific holiday configurations

---

## Table of Contents

- [HolidayViewset](#holidayviewset)
  - [Configuration](#configuration)
  - [Helper Methods](#helper-methods)
  - [API Endpoints](#api-endpoints)
- [EmployeeSpecificHolidayViewset](#employeespecificholidayviewset)
- [Models & Permissions](#models--permissions)
- [Usage Examples](#usage-examples)

---

## HolidayViewset

### Configuration

```python
class HolidayViewset(viewsets.ModelViewSet)
```

**Base Configuration:**
- **Queryset**: `Holiday.objects.all()`
- **Serializer**: `HolidaySerializer`
- **Permission Classes**: `[IsAuthenticated]`
- **Supported Holiday Types**:
  - Weekly Recurring
  - Monthly Recurring
  - Yearly Recurring
  - Non-recurring (One-time)

---

### Helper Methods

#### `get_client_info(request)`

Extracts client IP address and user agent for audit logging.

**Parameters:**
- `request`: Django request object

**Returns:**
```python
{
    'ip_address': str,
    'user_agent': str
}
```

**Logic:**
- Checks `HTTP_X_FORWARDED_FOR` header first (for proxied requests)
- Falls back to `REMOTE_ADDR` if no forwarding header exists

---

#### `create_log(request, action, model_name, record_id=None, changes=None)`

Creates audit log entries for all CRUD operations.

**Parameters:**
- `request`: Django request object
- `action`: String (CREATE, READ, UPDATE, DELETE, DELETE_ALL, VIEW)
- `model_name`: String (e.g., "Holiday")
- `record_id`: Optional UUID of the affected record
- `changes`: Optional dict containing change details

**Features:**
- Only logs for authenticated users
- Captures IP address and user agent
- Exception handling with console logging

---

#### `get_queryset(request)`

Filters holidays based on user's company and location access.

**Returns:**
- Filtered `Holiday` queryset based on user permissions
- Empty queryset if user has no company/location access

**Security:**
- Automatically applies company and location filters
- Uses `PrivateUserData._get_user_company_and_location()` for access control

---

## API Endpoints

### 1. Get Holidays

**Endpoint:** `GET /get-holidays`

**Permission Required:** `holiday.view`

**Description:** Retrieves a filtered list of holidays with pagination support.

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `company` | UUID | Filter by company ID |
| `location` | UUID | Filter by location ID |
| `recurring_weekly` | boolean | Filter weekly recurring holidays |
| `recurring_monthly` | boolean | Filter monthly recurring holidays |
| `recurring_yearly` | boolean | Filter yearly recurring holidays |
| `non_recurring` | boolean | Filter non-recurring holidays |
| `start_date` | date (YYYY-MM-DD) | Start date for range filter |
| `end_date` | date (YYYY-MM-DD) | End date for range filter |

**Response:**
```json
{
  "count": 25,
  "next": "url_to_next_page",
  "previous": null,
  "results": [
    {
      "id": "uuid",
      "name": "New Year",
      "date": "2025-01-01",
      "end_date": null,
      "is_recurring_weekly": false,
      "is_recurring_monthly": false,
      "is_recurring_yearly": true,
      "non_working_days": null,
      "company": "company_uuid",
      "location": "location_uuid"
    }
  ]
}
```

**Date Range Logic:**
- Matches holidays that fall within the range
- Matches holidays with end_date within the range
- Matches holidays that span across the entire range

---

### 2. Create Holiday

**Endpoint:** `POST /create-holidays`

**Permission Required:** `holiday.create`

**Description:** Creates a new holiday with auto-population of non-working days for weekly recurring holidays.

**Request Body:**
```json
{
  "name": "Weekend",
  "company": "company_uuid",
  "location": "location_uuid",
  "is_recurring_weekly": true,
  "date": null,
  "end_date": null,
  "description": "Weekly weekend holidays"
}
```

**Special Features:**

#### Auto-Population of Non-Working Days

For weekly recurring holidays without specified `non_working_days`:

1. Fetches company's attendance settings
2. Extracts working days configuration
3. Calculates non-working days as inverse of working days
4. Automatically populates `non_working_days` field

**Working Days Format Support:**
- List: `['Monday', 'Tuesday', 'Wednesday']`
- Comma-separated string: `"Monday,Tuesday,Wednesday"`
- Case-insensitive processing

**Validation:**
- Requires valid company ID for weekly holidays
- Validates attendance settings exist
- Ensures at least one non-working day exists

**Success Response (201 CREATED):**
```json
{
  "id": "uuid",
  "name": "Weekend",
  "is_recurring_weekly": true,
  "non_working_days": "saturday,sunday",
  "non_working_days_display": "Saturday, Sunday",
  "message": "Holiday created successfully with non-working days auto-populated from company settings"
}
```

**Error Responses:**

```json
// Company not found
{
  "error": "Company not found"
}

// No attendance settings
{
  "error": "Company attendance settings not found. Please configure company working days first."
}

// No non-working days available
{
  "error": "No non-working days available. All days are marked as working days in company settings."
}
```

---

### 3. Update Holiday

**Endpoint:** `PATCH /company/{company_id}/update-holiday/{holiday_id}`

**Permission Required:** `holiday.update`

**Description:** Updates a specific holiday with partial update support.

**URL Parameters:**
- `company_id`: UUID of the company
- `holiday_id`: UUID of the holiday to update

**Request Body (Partial Update Supported):**
```json
{
  "name": "Updated Holiday Name",
  "date": "2025-12-25",
  "description": "Updated description"
}
```

**Date Format Support:**
- YYYY-MM-DD (recommended)
- DD-MM-YYYY
- DD-MM-YY

**Special Behaviors:**

1. **Switching to Weekly Recurring:**
   - Auto-populates `non_working_days` if not provided
   - Clears `date` and `end_date` fields if empty strings

2. **Switching from Weekly:**
   - Clears `non_working_days` when changing away from weekly type

**Response:**
```json
{
  "id": "uuid",
  "name": "Updated Holiday Name",
  "company_id": "company_uuid",
  "non_working_days_display": "Saturday, Sunday",
  "message": "Holiday updated with auto-populated non-working days"
}
```

---

### 4. Delete Holiday

**Endpoint:** `DELETE /company/{company_id}/delete-holiday/{holiday_id}`

**Permission Required:** `holiday.delete`

**Description:** Deletes a specific holiday.

**URL Parameters:**
- `company_id`: UUID of the company
- `holiday_id`: UUID of the holiday to delete

**Response (200 OK):**
```json
{
  "message": "Holiday 'New Year' deleted successfully",
  "deleted_holiday_id": "holiday_uuid",
  "company_id": "company_uuid"
}
```

---

### 5. Delete All Holidays

**Endpoint:** `DELETE /company/{company_id}/delete-all-holidays`

**Permission Required:** `restricted.view`

**Description:** Deletes all holidays for a specific company.

**URL Parameters:**
- `company_id`: UUID of the company

**Response (200 OK):**
```json
{
  "message": "Successfully deleted 15 holidays for company 'Acme Corp'",
  "company_id": "company_uuid",
  "deleted_count": 15,
  "deleted_holidays": [
    {
      "id": "uuid1",
      "name": "Holiday 1"
    },
    {
      "id": "uuid2",
      "name": "Holiday 2"
    }
  ]
}
```

---

### 6. Get Company Holidays

**Endpoint:** `GET /company/{company_id}/holidays`

**Permission Required:** `analytics.view` OR `employee-leave.view` OR `hr-leave-requests.view`

**Description:** Retrieves all holidays for a specific company with comprehensive filtering and summary statistics.

**URL Parameters:**
- `company_id`: UUID of the company

**Query Parameters:**

| Parameter | Type | Description |
|-----------|------|-------------|
| `location_id` | UUID | Filter by location |
| `type` | string | Filter by type: 'weekly', 'monthly', 'yearly', 'non_recurring' |
| `start_date` | date | Start date for range |
| `end_date` | date | End date for range |
| `name` | string | Search by name (case-insensitive) |

**Response:**
```json
{
  "count": 50,
  "next": null,
  "previous": null,
  "company_id": "company_uuid",
  "company_name": "Acme Corp",
  "summary": {
    "total_holidays": 50,
    "weekly_recurring": 2,
    "monthly_recurring": 5,
    "yearly_recurring": 20,
    "non_recurring": 23
  },
  "results": [...]
}
```

---

### 7. Get Weekly Holidays

**Endpoint:** `GET /company/{company_id}/weekly-holidays`

**Permission Required:** `restricted.view`

**Description:** Retrieves all weekly recurring holidays for a company.

**Query Parameters:**
- `location_id`: Filter by location
- `name`: Search by name

**Response:**
```json
{
  "company_id": "company_uuid",
  "company_name": "Acme Corp",
  "holiday_type": "weekly_recurring",
  "total_count": 2,
  "holidays": [
    {
      "id": "uuid",
      "name": "Weekend",
      "non_working_days": "saturday,sunday",
      "is_recurring_weekly": true
    }
  ]
}
```

---

### 8. Get Monthly Holidays

**Endpoint:** `GET /company/{company_id}/monthly-holidays`

**Permission Required:** `restricted.view`

**Description:** Retrieves all monthly recurring holidays for a company.

**Query Parameters:**
- `location_id`: Filter by location
- `name`: Search by name
- `day`: Filter by specific day of month (1-31)

**Response:**
```json
{
  "company_id": "company_uuid",
  "company_name": "Acme Corp",
  "holiday_type": "monthly_recurring",
  "total_count": 3,
  "holidays": [...]
}
```

---

### 9. Get Yearly Holidays

**Endpoint:** `GET /company/{company_id}/yearly-holidays`

**Permission Required:** `restricted.view`

**Description:** Retrieves all yearly recurring holidays for a company.

**Query Parameters:**
- `location_id`: Filter by location
- `name`: Search by name
- `month`: Filter by month (1-12)
- `start_date` & `end_date`: Filter by date range

**Response:**
```json
{
  "company_id": "company_uuid",
  "company_name": "Acme Corp",
  "holiday_type": "yearly_recurring",
  "total_count": 10,
  "holidays": [...]
}
```

---

### 10. Check Date

**Endpoint:** `POST /check-date`

**Permission Required:** `restricted.view`

**Description:** Checks if a specific date is a holiday for a company.

**Request Body:**
```json
{
  "company_id": "company_uuid",
  "location_id": "location_uuid",  // Optional
  "date": "2025-12-25"
}
```

**Response:**
```json
{
  "date": "2025-12-25",
  "is_holiday": true,
  "company_id": "company_uuid"
}
```

**Logic:**
- Uses `Holiday.is_date_off()` model method
- Considers all holiday types (weekly, monthly, yearly, non-recurring)
- Optional location-specific checking

---

## EmployeeSpecificHolidayViewset

### Overview

```python
class EmployeeSpecificHolidayViewset(AuditLogMixin, viewsets.ViewSet)
```

**Features:**
- Inherits from `AuditLogMixin` for automatic audit logging
- Uses `ViewSet` for custom action-only endpoints
- Permission: `IsAuthenticated`

---

### API Endpoints

#### 1. Fetch Utils

**Endpoint:** `GET /fetch-utils`

**Description:** Retrieves utility data for employee-specific holidays (e.g., available employees, locations).

**Response:**
```json
{
  "employees": [...],
  "locations": [...],
  "companies": [...]
}
```

---

#### 2. Fetch Employee Specific Holidays

**Endpoint:** `GET /fetch-employee-specific-holidays`

**Description:** Retrieves all employee-specific holiday configurations.

**Response:**
```json
{
  "count": 10,
  "results": [
    {
      "id": "uuid",
      "employee": "employee_uuid",
      "holiday_name": "Birthday Leave",
      "date": "2025-06-15"
    }
  ]
}
```

---

#### 3. Create Employee Specific Holiday

**Endpoint:** `POST /create-employee-specific-holidays`

**Description:** Creates a new employee-specific holiday.

**Request Body:**
```json
{
  "employee": "employee_uuid",
  "holiday_name": "Personal Day",
  "date": "2025-08-20",
  "description": "Employee personal day off"
}
```

**Response (201 CREATED):**
```json
{
  "id": "uuid",
  "employee": "employee_uuid",
  "holiday_name": "Personal Day",
  "date": "2025-08-20"
}
```

---

#### 4. Update Employee Specific Holiday

**Endpoint:** `PUT /{pk}/update-employee-specific-holidays`

**Description:** Updates an existing employee-specific holiday.

**URL Parameters:**
- `pk`: UUID of the employee-specific holiday

**Request Body:**
```json
{
  "holiday_name": "Updated Personal Day",
  "date": "2025-08-21"
}
```

---

#### 5. Delete Employee Specific Holiday

**Endpoint:** `DELETE /{pk}/delete-employee-specific-holidays`

**Description:** Deletes an employee-specific holiday.

**URL Parameters:**
- `pk`: UUID of the employee-specific holiday

**Response (200 OK):**
```json
{
  "message": "Employee specific holiday deleted successfully"
}
```

---

#### 6. Bulk Update

**Endpoint:** `POST /bulk-update`

**Description:** Performs bulk updates on multiple employee-specific holidays.

**Request Body:**
```json
{
  "updates": [
    {
      "id": "uuid1",
      "holiday_name": "Updated Holiday 1"
    },
    {
      "id": "uuid2",
      "date": "2025-09-15"
    }
  ]
}
```

---

## Models & Permissions

### Holiday Model (Inferred)

**Fields:**
- `id`: UUID (Primary Key)
- `name`: String
- `date`: Date
- `end_date`: Date (Optional)
- `description`: Text (Optional)
- `company`: ForeignKey to Company
- `location`: ForeignKey to CompanyLocation
- `is_recurring_weekly`: Boolean
- `is_recurring_monthly`: Boolean
- `is_recurring_yearly`: Boolean
- `non_working_days`: String (comma-separated days)

**Model Methods:**
- `is_date_off(company, date, location=None)`: Class method to check if date is a holiday

---

### Permission System

The module uses a custom permission decorator: `@require_permission(resources, actions)`

**Permission Resources:**
- `holiday`: Standard holiday operations
- `restricted`: Administrative operations
- `analytics`: Analytics and reporting
- `employee-leave`: Employee leave management
- `hr-leave-requests`: HR leave request management

**Permission Actions:**
- `view`: Read access
- `create`: Create access
- `update`: Update access
- `delete`: Delete access

---

## Audit Logging

All operations are automatically logged with the following information:

**Logged Data:**
- User who performed the action
- Action type (CREATE, READ, UPDATE, DELETE, VIEW)
- Model name
- Record ID
- Timestamp
- IP address
- User agent
- Changes made (JSON)

**Log Entry Example:**
```python
{
    'id': uuid.uuid4(),
    'user': user_object,
    'action': 'CREATE',
    'model_name': 'Holiday',
    'record_id': 'holiday_uuid',
    'timestamp': timezone.now(),
    'ip_address': '192.168.1.1',
    'user_agent': 'Mozilla/5.0...',
    'changes': {
        'name': 'New Year',
        'date': '2025-01-01'
    }
}
```

---

## Usage Examples

### Example 1: Create a Weekly Weekend Holiday

```python
POST /create-holidays
Content-Type: application/json
Authorization: Bearer {token}

{
  "name": "Weekend",
  "company": "550e8400-e29b-41d4-a716-446655440000",
  "location": "660e8400-e29b-41d4-a716-446655440000",
  "is_recurring_weekly": true,
  "description": "Standard weekend"
}

# Response: Auto-populates non_working_days based on company settings
# If company works Mon-Fri, non_working_days will be "saturday,sunday"
```

---

### Example 2: Create a Yearly Holiday (New Year)

```python
POST /create-holidays
Content-Type: application/json
Authorization: Bearer {token}

{
  "name": "New Year's Day",
  "company": "550e8400-e29b-41d4-a716-446655440000",
  "location": "660e8400-e29b-41d4-a716-446655440000",
  "date": "2025-01-01",
  "is_recurring_yearly": true,
  "description": "New Year celebration"
}
```

---

### Example 3: Get All Holidays for a Date Range

```python
GET /get-holidays?start_date=2025-01-01&end_date=2025-12-31&company=550e8400-e29b-41d4-a716-446655440000
Authorization: Bearer {token}

# Returns all holidays (recurring and non-recurring) within 2025
```

---

### Example 4: Check if a Date is a Holiday

```python
POST /check-date
Content-Type: application/json
Authorization: Bearer {token}

{
  "company_id": "550e8400-e29b-41d4-a716-446655440000",
  "location_id": "660e8400-e29b-41d4-a716-446655440000",
  "date": "2025-12-25"
}

# Response:
{
  "date": "2025-12-25",
  "is_holiday": true,
  "company_id": "550e8400-e29b-41d4-a716-446655440000"
}
```

---

### Example 5: Update Holiday to Weekly Recurring

```python
PATCH /company/550e8400-e29b-41d4-a716-446655440000/update-holiday/770e8400-e29b-41d4-a716-446655440000
Content-Type: application/json
Authorization: Bearer {token}

{
  "is_recurring_weekly": true,
  "is_recurring_yearly": false
}

# Response: Automatically populates non_working_days from company settings
```

---

## Error Handling

### Common Error Responses

#### 400 Bad Request
```json
{
  "error": "Validation failed",
  "details": {
    "date": ["This field is required."]
  }
}
```

#### 404 Not Found
```json
{
  "error": "Holiday with ID {holiday_id} not found for company {company_id}"
}
```

#### 500 Internal Server Error
```json
{
  "error": "Failed to save holiday: Database connection error"
}
```

---

## Best Practices

### 1. Creating Weekly Holidays
- Let the system auto-populate `non_working_days` by not including it in the request
- Ensure company attendance settings are configured first
- Do not provide `date` or `end_date` for weekly recurring holidays

### 2. Date Filtering
- Always use YYYY-MM-DD format for date parameters
- Use date ranges for better performance with large datasets
- Combine filters to narrow results

### 3. Pagination
- Always use pagination for list endpoints to improve performance
- Default page size depends on API configuration
- Use `page` and `page_size` query parameters

### 4. Security
- All endpoints require authentication
- Permission checks are performed at the endpoint level
- Audit logs track all operations for compliance

### 5. Performance
- Filter by company_id to reduce query size
- Use specific endpoints (weekly, monthly, yearly) when possible
- Implement caching for frequently accessed holiday lists

---

## Dependencies

**Required Models:**
- `Holiday`
- `Company`
- `CompanyLocation`
- `CRUDLog`

**Required Utilities:**
- `PrivateUserData._get_user_company_and_location()`
- `EmployeeSpecificHolidayUtil`

**Required Serializers:**
- `HolidaySerializer`

**Required Permissions:**
- Custom permission system via `@require_permission` decorator

---

## Notes

1. **Audit Trail**: All operations are logged automatically for compliance and debugging
2. **Timezone Awareness**: All timestamps use `timezone.now()` for consistent time handling
3. **Flexible Date Formats**: Update endpoints support multiple date formats for convenience
4. **Automatic Calculation**: Weekly holidays auto-calculate non-working days from company settings
5. **Security First**: Company and location filtering ensures users only access authorized data

---

## Version History

*Document based on code analysis - update version information as needed*

---

## Support

For issues or questions regarding holiday management:
- Check audit logs for operation history
- Verify company attendance settings are configured
- Ensure proper permissions are assigned
- Review error messages for specific validation failures