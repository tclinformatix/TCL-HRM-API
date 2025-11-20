# Employee Export Documentation

## Overview
The `EmployeeExport` class provides comprehensive functionality for exporting employee data in various formats (Excel, PDF, CSV) with customizable filters and detail levels. It handles data retrieval, filtering, formatting, and file generation for employee information exports.

## Dependencies
```python
from django.utils import timezone
from django.db.models import Q
import pandas as pd
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
```

## Class: EmployeeExport

### Methods Overview

#### 1. `get_queryset()`
**Purpose:** Retrieve base queryset with optimized database queries using select_related and prefetch_related.

**Returns:** QuerySet of `EmployeeBasicInformation` objects

**Optimization:**
- `select_related`: Company, Department, Designation, Appointment Location, Working Location
- `prefetch_related`: Personal Information, Educational Information, Work Experience, Nationality Information, Contact Information, Medical History, Police Case Information, Bank Information

---

#### 2. `apply_filters(queryset, request)`
**Purpose:** Apply query parameter filters to the employee queryset.

**Parameters:**
- `queryset`: Base employee queryset
- `request`: HTTP request object containing query parameters

**Query Parameters:**

| Parameter | Type | Required | Description |
|-----------|------|----------|-------------|
| `company_id` | Integer | Yes | Company ID to filter employees |
| `department_id` | Integer | No | Department ID to filter by department |
| `location_id` | Integer | No | Location ID to filter by working location |
| `status` | String | No | Employee status (e.g., Active, Inactive) |
| `hire_date_from` | Date (YYYY-MM-DD) | No | Filter employees hired from this date |
| `hire_date_to` | Date (YYYY-MM-DD) | No | Filter employees hired until this date |
| `search` | String | No | Search in Employee ID, First Name, Last Name, Middle Name |

**Returns:**
- Filtered queryset ordered by `employee_id`
- Error dictionary if validation fails: `{"error": "error message"}`

**Validation:**
- Company ID is mandatory
- Validates existence of Company, Department, and Location objects
- Silently ignores invalid department/location IDs

---

#### 3. `get_export_data(queryset, include_detailed=False)`
**Purpose:** Extract and format employee data for export with proper field names instead of primary keys.

**Parameters:**
- `queryset`: Filtered employee queryset
- `include_detailed`: Boolean flag to include detailed information (default: False)

**Returns:** List of dictionaries containing employee data

**Behavior:**
- If `include_detailed=False`: Returns basic employee information
- If `include_detailed=True`: Returns comprehensive employee information including personal, contact, education, bank, medical, and work history

---

#### 4. `get_pdf_export_data(queryset)`
**Purpose:** Extract employee data specifically formatted for PDF export with fixed fields.

**Parameters:**
- `queryset`: Filtered employee queryset

**Returns:** List of dictionaries with PDF-specific fields

**Fixed PDF Fields:**
- Employee ID
- Full Name
- Employee Status
- Hiring Date
- Joining Date
- Department Name
- Designation Name
- Appointment Location Name
- Working Location Name
- Account Number
- Bank Name
- Personal Contact

---

#### 5. `_get_basic_employee_data(employee)` (Private)
**Purpose:** Extract basic employee information with resolved foreign key names.

**Parameters:**
- `employee`: EmployeeBasicInformation object

**Returns:** Dictionary with basic employee fields

**Fields Included:**
- Employee ID
- First Name, Middle Name, Last Name
- Full Name (computed)
- Employee Status
- Hiring Date, Joining Date, Termination Date
- Company Name
- Department Name
- Designation Name
- Appointment Location Name
- Working Location Name

**Date Format:** YYYY-MM-DD

---

#### 6. `_get_detailed_employee_data(employee)` (Private)
**Purpose:** Extract comprehensive employee information including all related data.

**Parameters:**
- `employee`: EmployeeBasicInformation object

**Returns:** Dictionary with detailed employee information

**Additional Information Included:**

**Personal Information:**
- Gender, Father's Name, Mother's Name, Marital Status, Spouse Name, Blood Group, Date of Birth

**Contact Information:**
- Personal Contact, Alternative Contact, Office Contact
- Personal Email, Office Email
- Present Address, Permanent Address

**Educational Information:**
- Highest Degree, Institution Name

**Nationality Information:**
- Nationality, National ID, Passport Number, SSN

**Bank Information:**
- Bank Name, Branch Name, Bank Address
- Account Holder Name, Account Number, Account Type

**Work Experience:**
- Previous Organization, Previous Designation
- Previous Joining Date, Previous Leaving Date

**Medical History:**
- Asthma, Diabetes, Heart Disease, Epilepsy, Kidney Disease, Blood Pressure History (Yes/No)
- Allergy History

**Police Case Information:**
- Police Case History (Yes/No)
- Police Case Description

**Error Handling:** Uses try-except blocks to handle missing related objects, providing empty strings as defaults.

---

#### 7. `_get_employee_data_for_pdf(employee)` (Private)
**Purpose:** Extract employee data specifically for PDF generation.

**Parameters:**
- `employee`: EmployeeBasicInformation object

**Returns:** Dictionary with PDF-specific fields

**Special Notes:**
- Uses `employee.employee_full_name()` method for full name
- Handles missing bank and contact information gracefully

---

#### 8. `_generate_filename(request, format_type)`
**Purpose:** Generate descriptive filename with filters and timestamp.

**Parameters:**
- `request`: HTTP request object with query parameters
- `format_type`: File extension (e.g., 'xlsx', 'pdf', 'csv')

**Returns:** Formatted filename string

**Filename Format:**
```
{filters}_{timestamp}_employee_details.{format_type}
```

**Timestamp Format:** `Mon-DD-YYYY_HH-MM-SS-AM/PM` (e.g., Aug-02-2024_02-30-22-PM)

**Filter Components:**
- Company Name
- Department Name
- Location Name
- Status Filter
- Date Range (hire_date_from to hire_date_to)
- Search Term (truncated to 10 characters)
- "detailed" flag if included

**Example:**
```
Acme_Corp_Engineering_Dhaka_status_Active_detailed_Nov-20-2025_03-45-12-PM_employee_details.xlsx
```

---

#### 9. `_get_column_mapping()` (Private)
**Purpose:** Define column name mappings for human-readable export headers and specify columns to exclude.

**Returns:** Tuple of (column_mapping, excluded_columns)

**Column Mapping Dictionary:**
Maps internal field names to display names (e.g., `'employee_id': 'Employee ID'`)

**Excluded Columns:**
- employee_first_name, employee_middle_name, employee_last_name (replaced by full_name)
- employee_termination_date
- spouse_name, mothers_name
- alternative_contact, ssn
- allergy_history, police_case_description
- highest_degree, institution_name
- passport_number, bank_address
- previous_organization, previous_designation, previous_joining_date, previous_leaving_date
- All individual medical history fields (asthma, diabetes, heart disease, epilepsy, kidney disease, blood pressure, police case)

---

#### 10. `_process_export_data(data, include_detailed=False)` (Private)
**Purpose:** Process export data by applying column mappings, exclusions, and adding serial numbers.

**Parameters:**
- `data`: List of employee data dictionaries
- `include_detailed`: Boolean flag (currently unused but available for future logic)

**Returns:** List of processed dictionaries with renamed columns

**Process:**
1. Adds 'SL no.' column with sequential numbering starting from 1
2. Applies column name mappings from `_get_column_mapping()`
3. Excludes specified columns
4. Converts internal field names to display names

---

#### 11. `_format_excel_sheet(worksheet, df)` (Private)
**Purpose:** Apply professional formatting to Excel worksheet.

**Parameters:**
- `worksheet`: openpyxl Worksheet object
- `df`: pandas DataFrame containing the data

**Formatting Applied:**

**Header Row:**
- Font: Bold, White text
- Fill: Green background (#00b050)
- Alignment: Center horizontal and vertical

**Column Widths:**
- Auto-adjusted based on content length
- Maximum width: 50 characters
- Minimum width: content length + 2

**Borders:**
- Thin borders applied to all cells

**Visual Result:**
Professional spreadsheet with clear headers, readable columns, and consistent styling.

---

#### 12. `_create_summary_data(queryset)` (Private)
**Purpose:** Generate summary statistics for the exported data.

**Parameters:**
- `queryset`: Employee queryset to summarize

**Returns:** List of dictionaries with summary metrics

**Summary Sections:**

**1. Employees by Status:**
- Counts employees grouped by status
- Format: Status name and count

**2. Employees by Department:**
- Counts employees grouped by department
- Sorted alphabetically
- Includes 'No Department' category for unassigned employees
- Format: Department name and count

**Output Format:**
```python
[
    {'Metric': 'Employees by Status', 'Value': ''},
    {'Metric': '  Active', 'Value': 45},
    {'Metric': '  Inactive', 'Value': 5},
    {'Metric': '', 'Value': ''},
    {'Metric': 'Employees by Department', 'Value': ''},
    {'Metric': '  Engineering', 'Value': 20},
    {'Metric': '  HR', 'Value': 10},
    ...
]
```

---

## Usage Examples

### Basic Export
```python
exporter = EmployeeExport()
queryset = exporter.get_queryset()
filtered_queryset = exporter.apply_filters(queryset, request)
data = exporter.get_export_data(filtered_queryset)
```

### Detailed Export
```python
exporter = EmployeeExport()
queryset = exporter.get_queryset()
filtered_queryset = exporter.apply_filters(queryset, request)
detailed_data = exporter.get_export_data(filtered_queryset, include_detailed=True)
```

### PDF Export
```python
exporter = EmployeeExport()
queryset = exporter.get_queryset()
filtered_queryset = exporter.apply_filters(queryset, request)
pdf_data = exporter.get_pdf_export_data(filtered_queryset)
```

### Generate Filename
```python
exporter = EmployeeExport()
filename = exporter._generate_filename(request, 'xlsx')
# Result: CompanyName_Department_Nov-20-2025_03-45-12-PM_employee_details.xlsx
```

---

## Data Structure Examples

### Basic Employee Data Structure
```python
{
    'employee_id': 'EMP001',
    'employee_first_name': 'John',
    'employee_middle_name': 'Michael',
    'employee_last_name': 'Doe',
    'full_name': 'John Michael Doe',
    'employee_status': 'Active',
    'employee_hiring_date': '2024-01-15',
    'employee_joining_date': '2024-02-01',
    'employee_termination_date': '',
    'company_name': 'Acme Corporation',
    'department_name': 'Engineering',
    'designation_name': 'Software Engineer',
    'appointment_location_name': 'Head Office',
    'working_location_name': 'Dhaka Branch'
}
```

### Detailed Employee Data Structure
Includes all basic fields plus:
```python
{
    # ... basic fields ...
    'gender': 'Male',
    'fathers_name': 'Richard Doe',
    'mothers_name': 'Jane Doe',
    'marital_status': 'Married',
    'spouse_name': 'Emily Doe',
    'blood_group': 'O+',
    'date_of_birth': '1990-05-15',
    'personal_contact': '+8801712345678',
    'personal_email': 'john.doe@email.com',
    'present_address': '123 Main St, Dhaka',
    'permanent_address': '456 Home St, Dhaka',
    'nationality': 'Bangladeshi',
    'national_id': '1234567890',
    'bank_name': 'ABC Bank',
    'account_number': '1234567890',
    'account_type': 'Savings',
    # ... other detailed fields ...
}
```

---

## Error Handling

### Filter Validation Errors
```python
# Missing company_id
{"error": "Company ID is required"}

# Invalid company_id
{"error": "Company not found"}
```

### Data Extraction
- Uses try-except blocks for all related object access
- Provides empty strings as default values for missing data
- Never raises exceptions during data extraction

---

## Notes

### Performance Optimization
- Uses `select_related()` for single-object relationships (ForeignKey)
- Uses `prefetch_related()` for multiple-object relationships (reverse ForeignKey, ManyToMany)
- Reduces database queries significantly for large datasets

### Date Formatting
- All dates exported in ISO format: YYYY-MM-DD
- Uses Python's `strftime()` method
- Returns empty string for None dates

### Boolean Fields
- Medical history fields converted to 'Yes'/'No' strings
- Default value: 'No' if information is missing

### Excel Dependencies
- Requires pandas and openpyxl libraries
- `EXCEL_AVAILABLE` flag indicates if dependencies are installed
- Gracefully handles missing dependencies

---

## Integration Points

### Models Used
- `EmployeeBasicInformation` (main model)
- `Company`, `CompanyLocation`, `CompanyDepartment`
- `EmployeePersonalInformation`
- `EmployeeEducationalInformation`
- `EmployeeWorkExperience`
- `EmployeeNationalityInformation`
- `EmployeeContactInformation`
- `EmployeeMedicalHistory`
- `EmployeePoliceCaseInformation`
- `EmployeeBankInformation`

### Expected in View/ViewSet
This class should be used within a Django REST Framework ViewSet or APIView that handles:
- File response generation (Excel, PDF, CSV)
- HTTP response headers for downloads
- Permission and authentication checks
- Query parameter parsing