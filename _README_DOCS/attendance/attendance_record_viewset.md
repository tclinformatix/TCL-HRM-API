# Attendance Module Documentation

## URL & Router Setup

``` python
path('api/service_attendance/', include('attendance.urls')),
router.register('attendance-records', AttendanceRecordViewSet, basename='attendance-records')
```

Registers the `AttendanceRecordViewSet` to manage attendance data
through REST API endpoints.

------------------------------------------------------------------------

## NumberedCanvas Class

A custom ReportLab canvas used to generate PDFs with:

-   Page numbers
-   Footer text (timestamp + company info)
-   Nexora logo support

### Methods

#### `__init__()`

Initializes the canvas and stores page states for later processing.

#### `showPage()`

Saves the current page state before switching pages.

#### `save()`

Iterates through all saved page states, applies: - Page numbering\
- Footer\
Then finalizes the PDF.

#### `draw_page_number(page_num, total_pages)`

Draws page number at bottom-right of each page.

#### `draw_footer()`

Adds two-line footer containing: - Auto-generated timestamp\
- Company credit line

#### `get_nexora_logo(width=50, height=50)`

Loads and returns the Nexora logo if it exists in the static directory.

------------------------------------------------------------------------

## AttendanceRecordViewSet

A Django REST Framework ViewSet responsible for managing attendance
records.

### Key Features

-   Logs CRUD actions\
-   Filters attendance by date, company, department, employee, status\
-   Computes holiday information\
-   Generates summary breakdowns\
-   Supports custom permissions via `@require_permission`

------------------------------------------------------------------------

## Helper Methods

### `get_client_info(request)`

Returns: - Client IP\
- User agent

### `create_log(request, action, model_name, record_id=None, changes=None)`

Writes CRUD logs using the `CRUDLog` model.

### `get_week_day_number(day_name)`

Returns numeric index (`0-6`) for weekday names.

### `get_company_non_working_days(company)`

Fetches recurring weekly holidays for a company.

------------------------------------------------------------------------

## API Endpoint: `/list-by-date`

### Method

`GET`

### Description

Returns attendance records for a specific date with optional filters.

### Required Query Params

-   `date` (YYYY-MM-DD)
-   `company_id`

### Optional Query Params

-   `employee_id`
-   `department_id`
-   `status`
-   `location_id`

### Response Contains

-   Selected date & weekday
-   Company information
-   Holiday info
-   Filter summary
-   Status breakdown
-   Department breakdown
-   Attendance list

### Example Response (Structure)

``` json
{
  "date": "2025-01-15",
  "weekday": "Wednesday",
  "is_holiday": false,
  "holiday_name": null,
  "holiday_info": null,
  "company": {
      "id": 1,
      "name": "TCL",
      "company_location": {...}
  },
  "summary": {
      "total_records": 120,
      "status_breakdown": {...},
      "department_breakdown": {...}
  },
  "attendance_records": [...]
}
```

------------------------------------------------------------------------

## Error Handling

Returns HTTP 400 with descriptive error when: - Missing `date` or
`company_id` - Invalid date format - Any unexpected exception

------------------------------------------------------------------------

## Logging

Every request to `/list-by-date` triggers: - Action: `READ` - Model:
`AttendanceRecord` - Log entry includes IP, user agent, query params &
record count.

