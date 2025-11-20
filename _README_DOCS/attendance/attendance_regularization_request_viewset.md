# Attendance Regularization API Documentation

## Overview
API endpoints for managing attendance regularization requests, including creating, updating, approving/rejecting requests, and viewing request history.

---

## Endpoints

## Base URl: api/service_attendance/attendance-regularization-requests/

### 1. Create Regularization Request
**POST** `/request-regularization/`

Creates a new attendance regularization request.

**Permission Required:** `attendance-regularization-request:create`

**Request Body:**
```json
{
  "attendance_record_id": "pk",
  "employee_id": "string",
  "date": "YYYY-MM-DD",
  "requested_check_in_time": "YYYY-MM-DD HH:MM:SS",
  "requested_check_out_time": "YYYY-MM-DD HH:MM:SS",
  "requested_status": "present|absent|late|half day|on leave|exchanged leave",
  "leave_type": "leave_policy_id",
  "reason": "string"
}
```

**Validations:**
- At least one of: `requested_check_in_time`, `requested_check_out_time`, or `requested_status` required
- `leave_type` required when `requested_status` is "on leave"
- Check-out must be after check-in
- Date must match check-in date
- No existing regularization request for the record
- Record must not be regularized or locked

**Response:** `201 Created`

---

### 2. Update Regularization Request
**PUT** `/update-request/{pk}/`

Updates a pending regularization request.

**Permission Required:** `attendance-regularization-request:update`

**Request Body:**
```json
{
  "requested_check_in_time": "YYYY-MM-DD HH:MM:SS",
  "requested_check_out_time": "YYYY-MM-DD HH:MM:SS",
  "requested_status": "present|absent|late|half day|on leave|exchanged leave",
  "leave_type": "leave_policy_id",
  "reason": "string"
}
```

**Validations:**
- Request must be in `pending` status
- Record must not be locked
- `leave_type` required when `requested_status` is "on leave"
- Times must match original request date

**Response:** `200 OK`

---

### 3. Approve/Reject Regularization
**PUT** `/approve-regularization/{pk}/`

Approves or rejects a regularization request with optional HR overrides.

**Permission Required:** `attendance-regularization-request:approve,reject`

**Request Body:**
```json
{
  "action": "approved|rejected",
  "reviewer_comments": "string",
  "approved_check_in_time": "YYYY-MM-DD HH:MM:SS",
  "approved_check_out_time": "YYYY-MM-DD HH:MM:SS",
  "approved_status": "present|absent|late|half day|on leave|exchanged leave",
  "leave_type": "leave_policy_id"
}
```

**Behavior:**
- **Approved:** Updates attendance record with approved values, marks as regularized, calculates work hours, deducts leave balance if applicable
- **Rejected:** Updates request status only
- HR can override employee's requested values

**Response:** `200 OK`

---

### 4. Get Pending Requests
**GET** `/pending-requests/`

Retrieves all pending regularization requests with filters.

**Permission Required:** `attendance-regularization-request:pending_request`

**Query Parameters:**
- `company_id` (required)
- `employee_id` (optional)
- `department_id` (optional)
- `date_from` (optional, YYYY-MM-DD)
- `date_to` (optional, YYYY-MM-DD)

**Response:** `200 OK`

---

### 5. Get Request History
**GET** `/request-history/`

Retrieves regularization request history with filters.

**Permission Required:** `attendance-regularization-request:view`

**Query Parameters:**
- `employee_id` (optional)
- `status` (optional: pending|approved|rejected)
- `date_from` (optional, YYYY-MM-DD)
- `date_to` (optional, YYYY-MM-DD)

**Behavior:**
- Superusers see all requests
- Regular users see only their own requests

**Response:** `200 OK`

---

### 6. List Attendance by Date
**GET** `/list-by-date/`

Lists attendance records for a specific date with statistics.

**Permission Required:** `attendance-regularization-request:view`

**Query Parameters:**
- `date` (required, YYYY-MM-DD)
- `company_id` (required)
- `employee_id` (optional)
- `department_id` (optional)
- `status` (optional)
- `location_id` (optional)

**Response Includes:**
- Attendance records
- Holiday information
- Status breakdown
- Department breakdown

**Response:** `200 OK`

---

## Common Features

### Logging
All actions are logged via `CRUDLog` with:
- User information
- IP address
- User agent
- Changes made

### Notifications
Notifications sent on:
- Request creation (to approvers)
- Request approval/rejection (to employee)

### Leave Integration
When status is "on leave":
- Creates/updates `LeaveRequest` 
- Deducts from `EmployeeLeaveBalance` on approval
- Clears check-in/check-out times
- Sets work hours to 0

---

## Status Flow
```
pending → approved → attendance record updated
       → rejected
```

## Work Hours Calculation
- Calculated from check-in/check-out times
- Accounts for break duration
- Calculates overtime based on shift schedule
- Set to 0 for "on leave" status