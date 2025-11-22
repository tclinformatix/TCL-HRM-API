# Attendance Settings API Documentation

## Overview
API endpoints for managing company attendance settings including tracking methods, working days, work hours, and attendance policies.

---

## Endpoints

## Base URl: api/service_attendance/attendance-settings/

### 

### 1. Get Attendance Settings
**GET** `/get-attendance-settings/`

Retrieves all attendance settings for user's accessible companies.

**Permission Required:** `attendance-settings:view`

**Response:** `200 OK`

---

### 2. Get Attendance Settings by Company
**GET** `/company/{company_id}/get-attendance-settings-id/`

Retrieves attendance settings for a specific company.

**Permission Required:** `restricted:view`

**Path Parameters:**
- `company_id` (required)

**Response:** `200 OK`
```json
{
  "company_id": "uuid",
  "company_name": "string",
  "attendance_settings": {...}
}
```

---

### 3. Create Attendance Settings
**POST** `/create-attendance-settings/`

Creates new attendance settings for a company.

**Permission Required:** `attendance-settings:create`

**Request Body:**
```json
{
  "company": "uuid",
  "tracking_methods": ["method1", "method2"],
  "working_days": ["Monday", "Tuesday"],
  "standard_work_hours": 8.0,
  "overtime_enabled": true,
  "geolocation_required": false,
  "strict_attendance": true,
  "auto_lock_enabled": false,
  "lock_day_of_month": 1
}
```

**Validations:**
- Company must not have existing attendance settings
- Tracking methods and working days must be valid

**Response:** `201 Created`

---

### 4. Update Attendance Settings by Company
**PATCH** `/update-by-company/{company_id}/`

Updates existing attendance settings for a company.

**Permission Required:** `attendance-settings:update`

**Path Parameters:**
- `company_id` (required)

**Request Body:** (all fields optional)
```json
{
  "tracking_methods": ["method1", "method2"],
  "working_days": ["Monday", "Tuesday"],
  "standard_work_hours": 8.5,
  "overtime_enabled": true,
  "geolocation_required": true,
  "strict_attendance": false,
  "auto_lock_enabled": true,
  "lock_day_of_month": 5
}
```

**Response:** `200 OK`

---

### 5. Delete Attendance Settings by Company
**DELETE** `/delete-by-company/{company_id}/`

Deletes attendance settings for a company.

**Permission Required:** `attendance-settings:delete`

**Path Parameters:**
- `company_id` (required)

**Behavior:**
- Deletes all associated work shifts
- Disables company attendance schedules
- Removes attendance settings

**Response:** `204 No Content`

---

## Fields Description

### tracking_methods
Methods used to track attendance (e.g., biometric, manual, GPS)

### working_days
Days of the week when employees work (e.g., Monday-Friday)

### standard_work_hours
Standard number of work hours per day (decimal)

### overtime_enabled
Whether overtime tracking is enabled

### geolocation_required
Whether geolocation verification is required for check-in/out

### strict_attendance
Whether strict attendance rules are enforced

### auto_lock_enabled
Whether automatic attendance record locking is enabled

### lock_day_of_month
Day of month when records are automatically locked (1-31)

---

## Common Features

### Logging
All CRUD operations logged with:
- User information
- IP address
- User agent
- Before/after states (for updates)
- Original data (for deletes)

### Data Access
- Filtered by user's accessible companies and locations
- Uses `PrivateUserData._get_user_company_and_location()`

---

## Error Responses

- `400 Bad Request` - Validation errors, general errors
- `404 Not Found` - Company or settings not found
- `204 No Content` - Successful deletion