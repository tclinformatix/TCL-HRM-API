# Employee Export ViewSet Documentation

## Overview
ViewSet for exporting employee information in multiple formats (CSV, Excel, PDF) with advanced filtering, formatting, and customizable layouts. Includes preview functionality and format availability checking.

## Endpoints

## Base URL: api/employee/employee-export-data/

### 1. GET /export-csv/
**Purpose:** Export filtered employee data as a CSV file.

**Query Parameters:**
- `company_id`: Company ID (required)
- `detailed`: Include detailed information (optional, default: 'false')
  - Values: 'true', 'false'
- **Additional filter parameters** (passed to `apply_filters` method):
  - `location_id`: Filter by location
  - `department_id`: Filter by department
  - `designation_id`: Filter by designation
  - `status`: Filter by employee status
  - Other employee-specific filters

**Authentication:**
- Requires authenticated user
- Requires 'restricted' permission with 'view' action

**Process:**
1. Validates company_id parameter
2. Applies filters to employee queryset
3. Retrieves export data (basic or detailed based on parameter)
4. Processes data with column mapping and exclusions
5. Generates CSV file with headers
6. Logs export action to audit trail

**CSV Structure:**
- **Headers:** Column names from processed data dictionary keys
- **Data Rows:** Employee records with mapped column names
- **Encoding:** UTF-8
- **Delimiter:** Comma (,)

**Column Mapping Applied:**
- Renames database field names to user-friendly display names
- Excludes internal/sensitive fields based on configuration
- Formats dates and boolean values

**Returns:**
- **Content-Type:** `text/csv`
- **Content-Disposition:** `attachment; filename="{generated_filename}.csv"`
- **Filename Format:** Based on filters and timestamp (see `_generate_filename` method)

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id or filter validation error
- `404 NOT_FOUND`: No data found for export
- `500 INTERNAL_SERVER_ERROR`: Export processing failed

**Audit Log Entry:**
```json
{
  "action": "EXPORT",
  "model_name": "EmployeeInformation",
  "record_id": "csv_export",
  "changes": {
    "format": "CSV",
    "count": 25,
    "detailed": false,
    "filters": {"company_id": "1", "department_id": "5"}
  }
}
```

---

### 2. GET /export-excel/
**Purpose:** Export filtered employee data as an Excel (.xlsx) file with multiple sheets and formatting.

**Query Parameters:**
- `company_id`: Company ID (required)
- `detailed`: Include detailed information with summary sheet (optional, default: 'false')
  - Values: 'true', 'false'
- **Additional filter parameters** (same as CSV export)

**Authentication:**
- Requires authenticated user
- Requires 'employee-list' permission with 'excel_export' action

**Dependencies:**
- Requires `pandas` library
- Requires `openpyxl` library
- Returns `501 NOT_IMPLEMENTED` if libraries unavailable

**Process:**
1. Validates company_id and library availability
2. Applies filters to employee queryset
3. Retrieves export data (basic or detailed)
4. Processes data with column mapping
5. Creates Excel file with pandas DataFrame
6. Applies custom formatting to worksheets
7. Adds summary sheet if detailed mode enabled

**Excel Structure:**

**Simple Mode (detailed=false):**
- **Sheet: "Employees"**
  - All employee records with formatted columns
  - Auto-sized columns
  - Header row formatting

**Detailed Mode (detailed=true):**
- **Sheet: "Employee Data"**
  - Complete employee information
  - Formatted headers and cells
  - Auto-sized columns
- **Sheet: "Summary"**
  - Statistical summary data
  - Department-wise counts
  - Status distribution
  - Other aggregate metrics

**Formatting Applied:**
- Bold header row
- Auto-adjusted column widths
- Number formatting for numeric fields
- Date formatting for date fields
- Cell alignment and borders

**Returns:**
- **Content-Type:** `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`
- **Content-Disposition:** `attachment; filename="{generated_filename}.xlsx"`

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id or filter validation error
- `404 NOT_FOUND`: No data found for export
- `501 NOT_IMPLEMENTED`: Required libraries not installed
- `500 INTERNAL_SERVER_ERROR`: Export processing failed

---

### 3. GET /export-pdf/
**Purpose:** Export filtered employee data as a professionally formatted PDF with company branding.

**Query Parameters:**
- `company_id`: Company ID (required)
- `layout`: Page orientation (optional, default: 'landscape')
  - Values: 'landscape', 'portrait'
- **Additional filter parameters** (same as CSV export)

**Authentication:**
- Requires authenticated user
- Requires 'employee-list' permission with 'export' action

**Dependencies:**
- Requires `reportlab` library
- Returns `501 NOT_IMPLEMENTED` if library unavailable

**Process:**
1. Validates company_id and library availability
2. Applies filters to employee queryset
3. Retrieves PDF-specific export data (optimized for printing)
4. Sets page size based on layout parameter
5. Builds PDF document with custom canvas for page numbers and footer
6. Adds company logo and branding
7. Creates formatted table with employee data

**PDF Structure:**

**Header Section:**
- **Company Logo:** 120x120px (left-aligned)
- **Company Name:** Large bold title (centered)
- **Report Title:** "Employee List" subtitle (centered, grey)
- **Layout:** 3-column table (logo | title+subtitle | spacer)

**Metadata Section:**
- **Location Information:**
  - Shows filtered location or all locations in data
  - Total employee count
- **Style:** 2-column table with bold labels

**Data Table:**
- **Columns (in order):**
  1. Employee ID (0.8")
  2. Name (1.8")
  3. Department (1.3")
  4. Designation (1.3")
  5. Phone (1.0")
  6. Hire Date (0.9")
  7. Join Date (0.9")
  8. Appointment Location (1.5")
  9. Work Location (1.5")
  10. Bank Name (1.0")
  11. Account Number (1.0")
  12. Status (0.7")

- **Header Row:**
  - Green background
  - White text
  - Bold font (10pt)
  - Center-aligned

- **Data Rows:**
  - Alternating white/light grey background
  - Black text (9pt)
  - Name, Department, Designation: Left-aligned
  - Other columns: Center-aligned
  - Text wrapping enabled (Paragraph style)
  - Top-aligned for multi-line cells

**Footer (Every Page):**
- **Line 1:** "© This report was auto generated by the TCL HRM System at {timestamp}."
- **Line 2:** "Developed by TCL Informatix."
- **Style:** Center-aligned, grey color (9pt Helvetica)
- **Position:** Bottom of page (0.3" margin)

**Page Numbers:**
- **Format:** "Page X of Y"
- **Position:** Bottom-right (0.65" from bottom, 0.5" from right)
- **Style:** Black text (10pt Helvetica)

**Page Sizes:**
- **Landscape:** A3 landscape (16.5" x 11.7")
- **Portrait:** Legal landscape (14" x 8.5")

**Margins:**
- Top: 0.4 inch
- Bottom: 0.7 inch (extra space for footer)
- Left/Right: 0.2 inch

**Features:**
- Repeating header row on each page
- Automatic page breaks
- Text wrapping in cells
- Company logo if available
- Dynamic column width scaling

**Returns:**
- **Content-Type:** `application/pdf`
- **Content-Disposition:** `attachment; filename="{generated_filename}.pdf"`

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id or filter validation error
- `404 NOT_FOUND`: No data found for export
- `501 NOT_IMPLEMENTED`: ReportLab library not installed
- `500 INTERNAL_SERVER_ERROR`: Export processing failed

---

### 4. GET /export-formats/
**Purpose:** Get information about available export formats and their dependencies.

**Query Parameters:** None

**Authentication:**
- Requires authenticated user
- Requires 'employee-list' permission with 'view' action

**Process:**
1. Checks availability of required libraries
2. Returns format information with status

**Returns:**
```json
{
  "csv": {
    "available": true,
    "description": "Comma-separated values format"
  },
  "excel": {
    "available": true,
    "description": "Microsoft Excel format",
    "requirements": null
  },
  "pdf": {
    "available": false,
    "description": "Portable Document Format",
    "requirements": "reportlab"
  }
}
```

**Fields:**
- `available`: Boolean indicating if format can be exported
- `description`: Human-readable format description
- `requirements`: Missing library names (only present if unavailable)

**Audit Log Entry:**
```json
{
  "action": "READ",
  "model_name": "EmployeeExportFormats",
  "record_id": "format_info"
}
```

---

### 5. GET /export-preview/
**Purpose:** Preview export data without generating a file download (useful for validating filters and seeing sample data).

**Query Parameters:**
- `company_id`: Company ID (required)
- `limit_rate`: Number of preview records to return (optional, default: '10')
- `detailed`: Include detailed fields (optional, default: 'false')
- **Additional filter parameters** (same as other exports)

**Authentication:**
- Requires authenticated user
- Requires 'employee-list' permission with 'export' action

**Process:**
1. Validates company_id
2. Applies filters to queryset
3. Limits results to preview count (default 10)
4. Retrieves and processes export data
5. Returns metadata and sample records

**Returns:**
```json
{
  "total_records_found": 150,
  "preview_records": 10,
  "fields": [
    "Employee ID",
    "Full Name",
    "Department",
    "Designation",
    "Phone Number",
    "Hire Date",
    "Join Date",
    "Status"
  ],
  "sample_data": [
    {
      "Employee ID": "EMP001",
      "Full Name": "John Doe",
      "Department": "Engineering",
      "Designation": "Software Developer",
      "Phone Number": "+1234567890",
      "Hire Date": "2024-01-15",
      "Join Date": "2024-01-20",
      "Status": "Active"
    }
  ],
  "filters_applied": {
    "company_id": "1",
    "department_id": "5",
    "detailed": "false",
    "limit_rate": "10"
  }
}
```

**Fields:**
- `total_records_found`: Total count of records matching filters (before limit)
- `preview_records`: Number of records returned in sample
- `fields`: List of column names that will be in export
- `sample_data`: Array of sample records (up to limit_rate)
- `filters_applied`: Echo of all query parameters used

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_id or invalid filters
- `500 INTERNAL_SERVER_ERROR`: Preview generation failed

**Audit Log Entry:**
```json
{
  "action": "READ",
  "model_name": "EmployeeExportPreview",
  "record_id": "preview",
  "changes": {
    "filters": {"company_id": "1", "limit_rate": "10"}
  }
}
```

---

## Helper Classes

### NumberedCanvas
**Purpose:** Custom ReportLab Canvas class for adding page numbers and footers to PDF documents.

**Methods:**

**`__init__(*args, **kwargs)`**
- Initializes canvas and empty page states list

**`showPage()`**
- Saves current page state before showing
- Enables page number calculation

**`save()`**
- Iterates through all saved page states
- Draws page numbers on each page
- Draws footer on each page
- Finalizes PDF

**`draw_page_number(page_num, total_pages)`**
- Formats: "Page X of Y"
- Position: Bottom-right with margins
- Font: Helvetica 10pt, black

**`draw_footer()`**
- Adds TCL branding and timestamp
- Two-line footer centered at bottom
- Font: Helvetica 9pt, grey color
- Dynamic timestamp from generation time

---

## Supporting Methods (from EmployeeExport utility class)

### apply_filters(queryset, request)
**Purpose:** Apply query parameter filters to employee queryset.

**Returns:** Filtered queryset or error dictionary

---

### get_export_data(queryset, include_detailed)
**Purpose:** Extract employee data from queryset with optional detailed information.

**Returns:** List of dictionaries with employee data

---

### get_pdf_export_data(queryset)
**Purpose:** Extract optimized employee data specifically for PDF export (condensed fields).

**Returns:** List of dictionaries with PDF-optimized data

---

### _process_export_data(data, include_detailed)
**Purpose:** Apply column name mapping and exclude sensitive/internal fields.

**Returns:** Processed list of dictionaries

---

### _generate_filename(request, extension)
**Purpose:** Generate descriptive filename based on filters and timestamp.

**Format:** `Employees_{company_name}_{filters}_{timestamp}.{extension}`

**Returns:** String filename

---

### _format_excel_sheet(worksheet, dataframe)
**Purpose:** Apply formatting to Excel worksheet (column widths, fonts, colors).

---

### _create_summary_data(queryset)
**Purpose:** Generate statistical summary data for detailed Excel export.

**Returns:** List of dictionaries with summary statistics

---

## Data Processing

### Column Mapping
- Converts internal field names to user-friendly display names
- Example: `employee_id` → "Employee ID"
- Example: `employee_first_name` → "First Name"

### Field Exclusions
- Removes sensitive fields (passwords, tokens)
- Removes internal IDs and timestamps
- Configurable per export type

### Data Formatting
- **Dates:** YYYY-MM-DD format
- **Booleans:** "Yes"/"No" or "Active"/"Inactive"
- **Nulls:** Empty string or "N/A"
- **Phone Numbers:** Preserved with formatting
- **Long Text:** Wrapped in PDF, truncated in CSV

---

## Permissions
- **CSV Export:** 'restricted' permission with 'view' action
- **Excel Export:** 'employee-list' permission with 'excel_export' action
- **PDF Export:** 'employee-list' permission with 'export' action
- **Formats List:** 'employee-list' permission with 'view' action
- **Preview:** 'employee-list' permission with 'export' action

---

## Dependencies

### Required (Always)
- Django REST Framework
- Python csv module

### Optional (Feature-Specific)
- **Excel Export:**
  - pandas
  - openpyxl
- **PDF Export:**
  - reportlab

### Graceful Degradation
- Missing libraries return `501 NOT_IMPLEMENTED` with helpful error messages
- `/export-formats/` endpoint shows which formats are available

---

## Audit Logging
All export operations are logged with:
- Action type (EXPORT, READ)
- Model name
- Record identifier
- Changes/metadata including:
  - Export format
  - Record count
  - Applied filters
  - Detailed mode status
  - Layout preferences

---

## Notes

### Performance Considerations
- Large datasets may take time to process
- PDF generation is more resource-intensive than CSV/Excel
- Preview endpoint limits records to avoid performance issues
- Querysets are evaluated once and reused

### File Size Guidelines
- **CSV:** Most efficient, smallest file size
- **Excel:** Moderate file size with formatting overhead
- **PDF:** Largest file size, optimized for printing

### Best Practices
- Use preview endpoint to validate filters before full export
- Use detailed mode only when necessary (larger files)
- Choose appropriate page layout for PDF (landscape for wide data)
- CSV recommended for programmatic processing
- Excel recommended for analysis and sharing
- PDF recommended for reports and printing

### Customization
- Company logo automatically included in PDF if available
- Column widths dynamically scaled to fit page
- Text wrapping prevents data truncation
- Timestamp included in footer for audit trail