# Bulk Employee Add ViewSet Documentation

## Overview
ViewSet for uploading and managing bulk employee creation/updates with all related information (personal, contact, bank, and salary structure data) through Excel file upload.

## Endpoints

## Base URL: api/employee/employee-bulk-operations/

### 1. GET /download-bulk-employee-add-template/
**Purpose:** Download an Excel template file for bulk employee data entry.

**Query Parameters:**
- `company_pk`: Company ID (required)

**Process:**
- Fetches company information
- Retrieves all designations, departments, locations, and salary structures for the company
- Generates Excel workbook with multiple sheets:
  - **Template - Bulk Employee Add**: Main data entry sheet with color-coded columns
  - **Designations Reference**: List of valid designations with codes
  - **Departments Reference**: List of valid departments with codes
  - **Locations Reference**: List of valid locations with codes
  - **Choice Fields Reference**: Valid values for dropdown fields (gender, marital status, blood group, account type)
  - **Salary Structures Reference**: Available salary structures with details

**Template Structure:**

**Column Color Coding:**
- **Dark Green (A-K)**: Required fields - Employee ID, First Name, Last Name, Department Code, Designation Code, Appointment Location Code, Working Location Code, Hiring Date, Joining Date
- **Yellow (L-R)**: Personal Information (Conditional) - Gender, Father's Name, Mother's Name, Marital Status, Spouse Name, Blood Group, Date of Birth
- **Orange (S-Y)**: Contact Information (Conditional) - Personal Contact, Alternative Contact, Office Contact, Personal Email, Office Email, Present Address, Permanent Address
- **Light Green (Z-AE)**: Bank Information (Optional) - Bank Name, Branch Name, Bank Address, Account Holder Name, Account Number, Account Type
- **Light Blue (AF-AI)**: Salary Structure (Conditional) - Salary Structure ID, Effective From, Custom Base Salary, Custom Hourly Rate

**Validation Rules:**
- **Personal Information**: If ANY personal field is filled, Father's Name, Mother's Name, and Date of Birth become REQUIRED
- **Contact Information**: If ANY contact field is filled, Personal Contact, Personal Email, Present Address, and Permanent Address become REQUIRED
- **Salary Structure**: If Salary Structure ID is provided, Effective From is REQUIRED and either Custom Base Salary OR Custom Hourly Rate (NOT BOTH)
- **Date Format**: YYYY-MM-DD (e.g., 2024-01-15)
- **Choice Fields**: Must match exact values from Choice Fields Reference sheet
- **Email Validation**: Must be valid email format

**Returns:** 
- Excel file download with filename: `{company_name}_bulk_employee_template.xlsx`
- Content-Type: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`

**Error Responses:**
- `400 BAD_REQUEST`: Missing company_pk parameter
- `404 NOT_FOUND`: Company not found
- `400 BAD_REQUEST`: Error generating template

---

### 2. POST /bulk-add-employee/
**Purpose:** Process uploaded Excel file to create/update multiple employees with all related information.

**Body (multipart/form-data):**
- `company_pk`: Company ID (required)
- `file`: Excel file (.xlsx) (required)

**Process:**

1. **File Validation:**
   - Validates company exists
   - Loads Excel workbook
   - Verifies 'Template - Bulk Employee Add' sheet exists

2. **Row Processing:**
   - Skips header row and empty rows
   - Extracts and validates all field data
   - Performs conditional validation based on field dependencies

3. **Data Validation:**
   - **Required Fields**: Employee ID, Department Code, Designation Code, Location Codes, Dates
   - **Lookup Validation**: Verifies department, designation, and location codes exist
   - **Date Parsing**: Converts dates to proper format
   - **Email Validation**: Validates email format using regex pattern
   - **Choice Validation**: Verifies gender, marital status, blood group, account type against valid choices
   - **Salary Structure Validation**: Checks structure exists and validates custom salary rules

4. **Conditional Requirements:**
   - **Personal Info**: If any personal field provided, validates Father's Name, Mother's Name, Date of Birth are present
   - **Contact Info**: If any contact field provided, validates Personal Contact, Personal Email, Present Address, Permanent Address are present
   - **Salary Structure**: If Salary Structure ID provided, validates Effective From and ensures only one of Base Salary or Hourly Rate

5. **Bulk Operations (in transaction):**
   - Creates new employees (bulk_create)
   - Creates user accounts for new employees with default password: `{company_prefix}@{employee_id}`
   - Creates employee leave balances based on company leave policies
   - Creates/updates personal information records
   - Creates/updates contact information records
   - Creates/updates bank information records
   - Creates/updates salary structure assignments

6. **Action Logging:**
   - Logs bulk operation with counts of created/updated records

**Default Values:**
- **Personal Email**: 'hr@tcl-bd.com' if not provided
- **Gender**: 'male' if not specified
- **Marital Status**: 'Single' if not specified
- **Account Type**: 'Salary' if not specified

**Returns:**
```json
{
  "success": true,
  "summary": {
    "total_processed": 10,
    "employees_created": 8,
    "employees_updated": 2,
    "personal_info_created": 5,
    "personal_info_updated": 1,
    "contact_info_created": 7,
    "contact_info_updated": 1,
    "bank_info_created": 6,
    "bank_info_updated": 0,
    "salary_structures_assigned": 4,
    "salary_structures_updated": 1,
    "errors_count": 2
  },
  "created_employee_ids": ["EMP001", "EMP002", ...],
  "updated_employee_ids": ["EMP099", "EMP100"],
  "errors": [
    "Row 5: Missing required fields (Employee ID, Department, Designation, Locations)",
    "Row 8: Invalid email format 'invalidemail'"
  ]
}
```

**Status Codes:**
- `201 CREATED`: All records processed successfully
- `207 MULTI_STATUS`: Partial success with some errors
- `400 BAD_REQUEST`: Missing required parameters or file processing error
- `404 NOT_FOUND`: Company not found

**Error Messages:**
- Row-level validation errors with specific field issues
- Missing required fields
- Invalid codes (department, designation, location, salary structure)
- Invalid date formats
- Invalid choice field values
- Invalid email formats
- Conditional requirement violations

---

## Data Models

### EmployeeBasicInformation
- employee_id (unique)
- employee_first_name, employee_middle_name, employee_last_name
- employee_company, employee_department, employee_designation
- employee_appointment_location, employee_working_location
- employee_hiring_date, employee_joining_date

### EmployeePersonalInformation
- employee_gender (choices: male, female, other)
- employee_fathers_name, employee_mothers_name
- employee_marital_status (choices: Single, Married, Divorced, Widowed)
- employee_spouse_name
- employee_blood_group (choices: A+, A-, B+, B-, O+, O-, AB+, AB-)
- employee_date_of_birth

### EmployeeContactInformation
- employee_personal_contact_no, employee_alternative_contact_no, employee_office_contact_no
- employee_personal_email, employee_office_email
- employee_present_address, employee_permanent_address

### EmployeeBankInformation
- bank_name, branch_name, bank_address
- account_holder_name, account_number
- account_type (choices: Salary, Savings, Current)

### EmployeeSalaryStructure
- employee, salary_structure
- effective_from, effective_to
- custom_base_salary, custom_hourly_rate
- is_active

---

## Permissions
- Requires authentication
- Requires 'employee-list' permission with 'create' action

---

## Notes
- All operations are performed within database transactions for data integrity
- Duplicate employee IDs are skipped (currently set to continue, not update)
- Empty rows and instruction rows are automatically skipped
- User accounts created with company-specific default passwords
- Leave balances automatically created based on active company leave policies
- Audit logs maintained for all bulk operations
- Salary structure assignments can override base salary or hourly rate from structure defaults