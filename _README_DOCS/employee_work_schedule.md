Employee Work Schedule API Documentation
Base URL
/api/business_company/employee-schedules/
Endpoints
1. Fetch All Schedules
Retrieve all employee work schedules.
URL: GET /fetch-all/
Success Response (200 OK):
json[
    {
        "id": 1,
        "employee": "EMP001",
        "workshift": 1,
        "effective_from": "2025-01-01",
        "effective_to": "2025-12-31",
        "is_current": true,
        "created_at": "2025-01-01T10:00:00Z",
        "updated_at": "2025-01-01T10:00:00Z"
    },
    {
        "id": 2,
        "employee": "EMP002",
        "workshift": 2,
        "effective_from": "2025-01-01",
        "effective_to": "2025-12-31",
        "is_current": true,
        "created_at": "2025-01-01T10:00:00Z",
        "updated_at": "2025-01-01T10:00:00Z"
    }
]

2. Fetch Schedule by ID
Retrieve a specific work schedule by its ID.
URL: GET /{schedule_id}/fetch-schedule/
Parameters:

schedule_id (string, path): Schedule ID

Success Response (200 OK):
json{
    "id": 1,
    "employee": "EMP001",
    "workshift": 1,
    "effective_from": "2025-01-01",
    "effective_to": "2025-12-31",
    "is_current": true,
    "created_at": "2025-01-01T10:00:00Z",
    "updated_at": "2025-01-01T10:00:00Z"
}
Error Responses:

404 Not Found: Schedule not found

json{
    "detail": "Schedule not found."
}

3. Create Employee Schedule
Create a new work schedule for a specific employee.
URL: POST /employee/{employee_code}/create/
Parameters:

employee_code (string, path): Employee ID/Code

Request Body:
json{
    "workshift": 1,
    "effective_from": "2025-01-01",
    "effective_to": "2025-12-31",
    "is_current": true
}
Success Response (201 Created):
json{
    "id": 1,
    "employee": "EMP001",
    "workshift": 1,
    "effective_from": "2025-01-01",
    "effective_to": "2025-12-31",
    "is_current": true,
    "created_at": "2025-01-01T10:00:00Z",
    "updated_at": "2025-01-01T10:00:00Z"
}
Error Responses:

404 Not Found: Employee not found

json{
    "detail": "Employee not found."
}

400 Bad Request: Overlapping schedule

json{
    "detail": "This schedule overlaps with an existing schedule for this employee."
}

4. Update Employee Schedule
Update the current work schedule for a specific employee.
URL: PATCH /employee/{employee_code}/update/
Parameters:

employee_code (string, path): Employee ID/Code

Request Body (partial update):
json{
    "workshift": 2,
    "effective_to": "2025-06-30"
}
Success Response (200 OK):
json{
    "id": 1,
    "employee": "EMP001",
    "workshift": 2,
    "effective_from": "2025-01-01",
    "effective_to": "2025-06-30",
    "is_current": true,
    "created_at": "2025-01-01T10:00:00Z",
    "updated_at": "2025-01-15T14:30:00Z"
}
Error Responses:

404 Not Found: No current schedule found

json{
    "detail": "No current work schedule found for this employee."
}

5. Delete Employee Schedule
Delete the current work schedule for a specific employee.
URL: DELETE /employee/{employee_code}/delete/
Parameters:

employee_code (string, path): Employee ID/Code

Success Response (204 No Content):
(Empty response body)
Error Responses:

404 Not Found: No current schedule found

json{
    "detail": "No current work schedule found for this employee."
}

6. Get Current Employee Schedule
Retrieve the current work schedule for a specific employee.
URL: GET /employee/{employee_code}/current/
Parameters:

employee_code (string, path): Employee ID/Code

Success Response (200 OK):
json{
    "id": 1,
    "employee": "EMP001",
    "workshift": 1,
    "effective_from": "2025-01-01",
    "effective_to": "2025-12-31",
    "is_current": true,
    "created_at": "2025-01-01T10:00:00Z",
    "updated_at": "2025-01-01T10:00:00Z"
}
Error Responses:

404 Not Found: No current schedule found

json{
    "detail": "No current work schedule found for this employee."
}

Complete URL Examples
Development Environment
GET http://127.0.0.1:8000/api/business_company/employee-schedules/fetch-all/
GET http://127.0.0.1:8000/api/business_company/employee-schedules/1/fetch-schedule/
POST http://127.0.0.1:8000/api/business_company/employee-schedules/employee/EMP001/create/
PATCH http://127.0.0.1:8000/api/business_company/employee-schedules/employee/EMP001/update/
DELETE http://127.0.0.1:8000/api/business_company/employee-schedules/employee/EMP001/delete/
GET http://127.0.0.1:8000/api/business_company/employee-schedules/employee/EMP001/current/
Request Headers
Content-Type: application/json
Accept: application/json
Authentication

Current configuration: IsAuthenticated (no authentication required)
All operations are logged for audit purposes with IP address and user agent

Notes

All timestamps are in UTC format
Employee codes are case-sensitive
Date format: YYYY-MM-DD
The system prevents overlapping schedules for the same employee
All operations are logged in the CRUD audit system