# Employee Basic Information ViewSet Documentation

## Overview
ViewSet for managing employee basic information. Handles CRUD operations for employee records including user account creation, leave balance initialization, and file cleanup on deletion.

## Endpoints

### Base URL: `api/employee/employees/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch all employees within user's authorized scope with optional company filtering.

**Permissions Required:** 
- Any of the following permissions with `view` access:
  - `overtime-records`, `company-department`, `company-location`, `designation`, `bonus-records`
  - `salary-advance-management`, `employee-permissions`, `employee-role-assign`, `loan-analytics`
  - `loan-calculator`, `hr-leave-requests`, `leave-balance`, `leave-reports`, `signatory-layers`
  - `investment-signatory`, `employee-list`, `company-termination`, `employee-allowances`
  - `employee-deductions`, `employee-hierarchy`, `employee-investment`, `employee-loans`
  - `employee-salary-management`, `employee-salary-structures`, `termination-signatory`
  - `payment-method-management`, `payroll-record-management`, `payroll-run-management`
  - `payroll-signatory`, `generate-documents`, `encashment-signatory-layers`

**Query Parameters:**
- `company_id` (optional): Filter employees by specific company ID

**Process:**
1. Retrieves employees filtered by user's authorized companies and locations
2. Orders results by employee_id
3. If company_id provided, filters results for that specific company

**Returns:**
```json
[
  {
    "employee_id": "EMP001",
    "employee_first_name": "John",
    "employee_last_name": "Doe",
    "employee_company": 1,
    "employee_working_location": 2,
    ...
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /{pk}/fetch-employee/
**Purpose:** Fetch basic information for a single employee by employee ID.

**Permissions Required:**
- `employee-list` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format (e.g., "EMP001")

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_first_name": "John",
  "employee_last_name": "Doe",
  "employee_company": 1,
  "employee_working_location": 2,
  "employee_designation": 5,
  "employee_department": 3,
  ...
}
```

**Error Responses:**
- `404 NOT_FOUND`: Employee not found

---

## 3. GET /{pk}/fetch-employee-detail/
**Purpose:** Fetch comprehensive detailed information for a single employee including related data (contact, bank, salary, etc.).

**Permissions Required:**
- `employee-list` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_first_name": "John",
  "employee_last_name": "Doe",
  "personal_information": {...},
  "contact_information": {...},
  "bank_information": {...},
  "salary_structure": {...},
  "educational_information": {...},
  "work_experience": {...},
  ...
}
```

**Error Responses:**
- `404 NOT_FOUND`: Employee not found

---

## 4. POST /create-employee-user-account/
**Purpose:** Create user accounts for employees who don't have one yet.

**Permissions Required:**
- `add-employee` with `administer` permission

**Process:**
- Uses EmployeeUtils to create user accounts
- Typically used for bulk user account creation or migration scenarios

**Returns:**
```json
{
  "created_accounts": [...],
  "status": "success"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Error during account creation

---

## 5. POST /create/
**Purpose:** Create a new employee record with automatic user account and leave balance initialization.

**Permissions Required:**
- `add-employee` with `create` permission

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "employee_first_name": "John",
  "employee_last_name": "Doe",
  "employee_company": 1,
  "employee_working_location": 2,
  "employee_designation": 5,
  "employee_department": 3,
  "employee_hiring_date": "2025-01-15",
  "employee_joining_date": "2025-01-15",
  ...
}
```

**Body Parameters:**
- `employee_id` (required): Unique employee identifier
- `employee_first_name` (required): Employee's first name
- `employee_last_name` (required): Employee's last name
- `employee_company` (required): Company ID
- `employee_working_location` (required): Working location ID
- `employee_designation` (required): Designation ID
- `employee_department` (required): Department ID
- `employee_hiring_date` (required): Date of hiring (YYYY-MM-DD)
- `employee_joining_date` (required): Date of joining (YYYY-MM-DD)
- Additional optional fields as per EmployeeBasicInformationSerializer

**Process:**
1. **Employee Creation:**
   - Validates and creates employee record
   
2. **User Account Creation:**
   - Creates User account if doesn't exist
   - Username = employee_id
   - Default password = `{company_prefix}@{employee_id}`
   - Sets is_active = True, is_verified = True
   - Links user to employee profile

3. **Leave Balance Initialization:**
   - Finds all active leave policies for employee's company
   - Creates EmployeeLeaveBalance records for current year
   - Initializes leave_balance = leave_days_per_year
   - Sets total_used_days = 0

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_first_name": "John",
  "employee_last_name": "Doe",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (missing required fields, invalid data, duplicate employee_id)

**Important Notes:**
- Employee ID must be unique across the system
- User account is automatically created with default password
- Leave balances are automatically initialized for current year
- Transaction is atomic - all operations succeed or all fail

---

## 6. PUT /{pk}/update/
**Purpose:** Update an existing employee's basic information.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Request Body:**
```json
{
  "employee_first_name": "John",
  "employee_last_name": "Doe",
  "employee_designation": 6,
  "employee_department": 4,
  ...
}
```

**Updateable Fields:**
- All fields in EmployeeBasicInformationSerializer except employee_id
- Common fields: name, designation, department, location, dates, contact info, etc.

**Restricted Fields:**
- `employee_id` cannot be changed after creation

**Process:**
1. Retrieves current employee data
2. Validates and applies updates
3. Tracks changes between old and new data
4. Logs update action with change history

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_first_name": "John",
  "employee_last_name": "Doe",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Employee not found

---

## 7. DELETE /{pk}/delete/
**Purpose:** Delete an employee record with comprehensive cleanup of related files and data.

**Permissions Required:**
- `employee-list` with `delete` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Process:**

1. **Self-Deletion Prevention:**
   - Checks if logged-in user is trying to delete their own account
   - Returns 403 FORBIDDEN if true

2. **File Cleanup:**
   
   **Employee Photo:**
   - Deletes employee_photo file if exists
   
   **Educational Certificates:**
   - employee_bachelor_certificate
   - employee_diploma_certificate
   - employee_hsc_certificate
   - employee_phd_certificate
   - employee_ssc_certificate
   - employee_master_certificate
   
   **Work Experience Documents:**
   - employee_previous_organization_experience_certificate
   
   **Nationality Documents:**
   - employee_passport_scanned_copy
   - employee_national_id_scanned_copy
   - employee_other_nationality_document

3. **User Account Cleanup:**
   - Attempts to delete associated HRMUser record
   - Continues if HRMUser doesn't exist

4. **Employee Record Deletion:**
   - Deletes employee record (cascades to related data)

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `403 FORBIDDEN`: User attempting to delete own account
- `404 NOT_FOUND`: Employee not found

**Important Notes:**
- All file deletions check for file existence before removal
- Transaction is atomic - all operations succeed or all fail
- Cascade deletion removes related records (personal info, contact info, bank info, etc.)
- Superuser can delete any employee including themselves (fallback)
- All files are permanently deleted from filesystem

---

## Related Data Models

### Automatically Managed on Create:
- **User Account**: Created with default credentials
- **Leave Balances**: Initialized for all active company leave policies

### Automatically Cleaned on Delete:
- **EmployeeEducationalInformation**: Educational certificates
- **EmployeeWorkExperience**: Experience certificates
- **EmployeeNationalityInformation**: Nationality documents
- **HRMUser**: Associated user account
- **All related models**: Via cascade delete

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching employee data (fetch_all, fetch_employee, fetch_employee_detail)
- `CREATE`: Creating new employees
- `UPDATE`: Updating employee information
- `DELETE`: Deleting employees

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeeBasicInformation or EmployeeDetailView)
- Record ID (employee_id)
- Changes made (before/after for updates)
- Timestamp

---

## Business Rules

### Employee ID:
- Must be unique across the system
- Cannot be changed after creation
- Used as username for user account

### User Account Creation:
- Username = employee_id
- Default password format: `{company_prefix}@{employee_id}`
- Only created if user doesn't already exist
- Automatically linked to employee profile

### Leave Balance Initialization:
- Automatically creates balance records for current year
- Only for active leave policies in employee's company
- Initial balance = policy's leave_days_per_year
- Initial used days = 0

### Self-Deletion Protection:
- Employees cannot delete their own account
- Exception: Superuser can delete any account
- Prevents accidental self-lockout

### File Management:
- Files are physically deleted from filesystem
- Checks for file existence before deletion
- Handles missing files gracefully

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

This ensures users can only view/modify employees within their authorized scope.

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid data, duplicate employee_id
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions, self-deletion attempt
- `404 NOT_FOUND`: Employee not found
- `500 INTERNAL_SERVER_ERROR`: Server-side errors

---

## Important Notes

### Password Security:
- Default passwords follow format: `{company_prefix}@{employee_id}`
- Users should change password on first login
- Passwords are hashed using Django's default hasher

### Data Integrity:
- All create/update/delete operations are atomic
- Failed operations rollback all changes
- Related data is managed through Django's ORM cascade

### File Storage:
- Files are stored according to model's upload_to configuration
- Physical files are deleted on employee deletion
- No orphaned files are left in the system

### Leave Balance:
- Only active leave policies are considered
- Balances are created for current year only
- Historical balances must be managed separately

### User Account:
- One-to-one relationship with employee
- Deletion of employee doesn't automatically delete User (handled separately via HRMUser)
- is_active and is_verified set to True by default



# Employee Personal Information ViewSet Documentation

## Overview
ViewSet for managing employee personal information including demographics, family details, and personal attributes. Supports individual CRUD operations and bulk upload via Excel/CSV files.

## Endpoints

### Base URL: `api/employee/employee-personal-info/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch personal information for all employees within user's authorized scope.

**Permissions Required:**
- `restricted` with `view` permission

**Returns:**
```json
[
  {
    "employee_id": "EMP001",
    "employee_gender": "male",
    "employee_fathers_name": "John Doe Sr.",
    "employee_mothers_name": "Jane Doe",
    "employee_marital_status": "Single",
    "employee_spouse_name": null,
    "employee_blood_group": "A+",
    "employee_date_of_birth": "1990-01-15"
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /{pk}/fetch-personal-info/
**Purpose:** Fetch personal information for a single employee by employee ID.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format (e.g., "EMP001")

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_gender": "male",
  "employee_fathers_name": "John Doe Sr.",
  "employee_mothers_name": "Jane Doe",
  "employee_marital_status": "Married",
  "employee_spouse_name": "Sarah Doe",
  "employee_blood_group": "A+",
  "employee_date_of_birth": "1990-01-15"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Personal information not found for employee

---

## 3. POST /create/
**Purpose:** Create personal information record for an employee.

**Permissions Required:**
- `employee-list` or `add-employee` with `create` or `update` permission

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "employee_gender": "male",
  "employee_fathers_name": "John Doe Sr.",
  "employee_mothers_name": "Jane Doe",
  "employee_marital_status": "Single",
  "employee_spouse_name": null,
  "employee_blood_group": "A+",
  "employee_date_of_birth": "1990-01-15"
}
```

**Body Parameters:**
- `employee_id` (required): Employee ID - must exist in system
- `employee_gender` (required): Gender choice
  - Valid values: `male`, `female`, `other`, `prefer_not_to_say`
- `employee_fathers_name` (required): Father's full name
- `employee_mothers_name` (required): Mother's full name
- `employee_marital_status` (required): Marital status
  - Valid values: `Single`, `Married`, `Divorced`, `Widowed`, `Widower`
- `employee_spouse_name` (conditional): Spouse name - required if marital_status is `Married`
- `employee_blood_group` (optional): Blood group
  - Valid values: `A+`, `A-`, `B+`, `B-`, `AB+`, `AB-`, `O+`, `O-`
- `employee_date_of_birth` (required): Date of birth (YYYY-MM-DD)

**Validation Rules:**
- Employee must exist in the system
- Gender must be from valid choices
- Marital status must be from valid choices
- Spouse name required only when marital_status is "Married"
- Date of birth must be valid date in YYYY-MM-DD format
- Blood group must be from valid choices or null

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_gender": "male",
  "employee_fathers_name": "John Doe Sr.",
  "employee_mothers_name": "Jane Doe",
  "employee_marital_status": "Single",
  "employee_spouse_name": null,
  "employee_blood_group": "A+",
  "employee_date_of_birth": "1990-01-15"
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (invalid choices, missing required fields, invalid date format)

---

## 4. PUT /{pk}/update/
**Purpose:** Update personal information for an existing employee.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "employee_gender": "male",
  "employee_fathers_name": "John Doe Sr.",
  "employee_mothers_name": "Jane Doe",
  "employee_marital_status": "Married",
  "employee_spouse_name": "Sarah Doe",
  "employee_blood_group": "O+",
  "employee_date_of_birth": "1990-01-15"
}
```

**Updateable Fields:**
- All fields except employee_id (employee reference cannot be changed)

**Process:**
1. Retrieves existing personal information
2. Validates updated data
3. Tracks changes between old and new data
4. Logs update action with change history

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_gender": "male",
  "employee_marital_status": "Married",
  "employee_spouse_name": "Sarah Doe",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Personal information not found

---

## 5. DELETE /{pk}/delete/
**Purpose:** Delete personal information record for an employee.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Process:**
1. Retrieves personal information record
2. Logs data before deletion
3. Permanently deletes the record

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `404 NOT_FOUND`: Personal information not found

**Important Notes:**
- This only deletes the personal information record, not the employee
- Operation is atomic - all or nothing

---

## 6. GET /personal-information-bulk-template-download/
**Purpose:** Download Excel template for bulk personal information upload with instructions and sample data.

**Permissions Required:**
- `employee-list` with `create` permission

**Process:**
- Generates Excel workbook with styled headers
- Includes sample data row
- Provides detailed instructions for valid values

**Template Structure:**

**Headers (Row 1):**
- `employee_id`
- `employee_gender`
- `employee_fathers_name`
- `employee_mothers_name`
- `employee_marital_status`
- `employee_spouse_name`
- `employee_blood_group`
- `employee_date_of_birth`

**Sample Data (Row 2):**
- Example: `EMP001`, `male`, `John Doe Sr.`, `Jane Doe`, `Single`, ``, `A+`, `1990-01-15`

**Instructions (Row 4 onwards):**
- Gender Options: `male`, `female`, `other`, `prefer_not_to_say`
- Marital Status Options: `Single`, `Married`, `Divorced`, `Widowed`, `Widower`
- Blood Group Options (Optional): `A+`, `A-`, `B+`, `B-`, `AB+`, `AB-`, `O+`, `O-`
- Date Format: YYYY-MM-DD (e.g., 1990-01-15)
- Note: employee_spouse_name is optional and can be left empty for non-married status

**Styling:**
- Headers: Bold with light gray background
- Sample data: Normal text
- Instructions: Italic gray text
- Auto-adjusted column widths

**Returns:**
- Excel file download with filename: `personal_information_template.xlsx`
- Content-Type: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`

---

## 7. POST /personal-information-bulk-upload/
**Purpose:** Bulk upload employee personal information from CSV or Excel file with comprehensive validation.

**Permissions Required:**
- `employee-list` with `create` permission

**Query Parameters:**
- `company_id` (required): Company ID for employee filtering

**Body (multipart/form-data):**
- `file`: CSV or Excel file (.csv, .xlsx, .xls) (required)

**Process:**

1. **File Validation:**
   - Validates company exists
   - Validates file format (CSV or Excel)
   - Loads file into DataFrame

2. **Data Cleaning:**
   - Removes comment rows (starting with #)
   - Removes empty rows (null employee_id)
   - Filters for active employees in specified company

3. **Per-Row Validation:**
   
   **Employee Validation:**
   - Employee must exist in company
   - Employee must have 'Active' status
   - Employee must be in user's accessible scope

   **Gender Validation:**
   - Must be one of: `male`, `female`, `other`, `prefer_not_to_say`
   - Case-insensitive validation

   **Marital Status Validation:**
   - Must be one of: `Single`, `Married`, `Divorced`, `Widowed`, `Widower`
   - Case-sensitive validation

   **Blood Group Validation:**
   - Optional field
   - If provided, must be one of: `A+`, `A-`, `B+`, `B-`, `AB+`, `AB-`, `O+`, `O-`

   **Date of Birth Validation:**
   - Required field
   - Supports multiple formats: `YYYY-MM-DD`, `MM/DD/YYYY`, `DD/MM/YYYY`, `YYYY/MM/DD`
   - Automatically converts to YYYY-MM-DD format

   **Required Fields:**
   - `employee_fathers_name`: Must be provided
   - `employee_mothers_name`: Must be provided
   - `employee_date_of_birth`: Must be valid date

   **Conditional Fields:**
   - `employee_spouse_name`: Required if marital_status is `Married`
   - If marital_status is not `Married`, spouse_name is automatically cleared

4. **Record Creation/Update:**
   - Creates new record if doesn't exist
   - Updates existing record if already exists
   - Uses `get_or_create` for atomic operations

**CSV/Excel Format:**

**Required Columns:**
```
employee_id | employee_gender | employee_fathers_name | employee_mothers_name | employee_marital_status | employee_spouse_name | employee_blood_group | employee_date_of_birth
```

**Example Rows:**
```
EMP001 | male | John Doe Sr. | Jane Doe | Single |  | A+ | 1990-01-15
EMP002 | female | Robert Smith | Mary Smith | Married | David Johnson | B+ | 1985-05-20
EMP003 | male | William Brown | Lisa Brown | Divorced |  | O- | 1988-11-30
```

**Returns:**
```json
{
  "total_rows": 50,
  "successful": 45,
  "failed": 5,
  "errors": [
    "Row 3: Employee EMP999 not found or not accessible",
    "Row 7: Invalid gender 'unknown' for employee EMP005",
    "Row 12: Father's name is required for employee EMP010",
    "Row 18: Invalid date format '15-01-1990' for employee EMP015. Use YYYY-MM-DD format",
    "Row 25: Spouse name is required for married employee EMP020"
  ]
}
```

**Common Validation Errors:**

**Employee Errors:**
- "Employee {employee_id} not found or not accessible"

**Gender Errors:**
- "Invalid gender '{gender}' for employee {employee_id}"

**Marital Status Errors:**
- "Invalid marital status '{status}' for employee {employee_id}"

**Date Errors:**
- "Invalid date format '{date}' for employee {employee_id}. Use YYYY-MM-DD format"
- "Error parsing date '{date}' for employee {employee_id}: {error_message}"

**Required Field Errors:**
- "Father's name is required for employee {employee_id}"
- "Mother's name is required for employee {employee_id}"
- "Date of birth is required for employee {employee_id}"

**Conditional Field Errors:**
- "Spouse name is required for married employee {employee_id}"

**Error Responses:**
- `400 BAD_REQUEST`: No file provided, invalid file format, company_id missing, file processing error
- `404 NOT_FOUND`: Company not found

**Important Notes:**
- All operations are atomic - transaction rolls back on any database error
- Existing records are updated, not duplicated
- Row numbers in error messages correspond to Excel rows (starting from 2)
- Comments (rows starting with #) are automatically skipped
- Empty rows are automatically skipped
- Date format is flexible - multiple formats supported
- Case-insensitive for gender, case-sensitive for marital status
- Spouse name automatically cleared for non-married employees

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching personal information (fetch_all, fetch_personal_info)
- `CREATE`: Creating new personal information records
- `UPDATE`: Updating personal information
- `DELETE`: Deleting personal information records
- `DOWNLOAD_TEMPLATE`: Downloading bulk upload template
- `BULK_UPLOAD`: Bulk uploading personal information

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeePersonalInformation)
- Record ID (employee_id or 'all'/'bulk'/'template')
- Changes made (before/after for updates)
- For bulk uploads: total_rows, successful, failed counts
- Timestamp

---

## Business Rules

### Gender Options:
- `male`: Male
- `female`: Female
- `other`: Other
- `prefer_not_to_say`: Prefer not to say

### Marital Status Options:
- `Single`: Never married
- `Married`: Currently married
- `Divorced`: Divorced
- `Widowed`: Widowed (female)
- `Widower`: Widower (male)

### Blood Group Options (Optional):
- `A+`, `A-`: Type A positive/negative
- `B+`, `B-`: Type B positive/negative
- `AB+`, `AB-`: Type AB positive/negative
- `O+`, `O-`: Type O positive/negative

### Spouse Name Rules:
- **Required** when marital_status is `Married`
- **Optional/Cleared** for all other statuses
- Automatically set to null for non-married employees during bulk upload

### Date of Birth:
- Must be valid date
- Preferred format: YYYY-MM-DD
- Bulk upload supports multiple formats for flexibility
- Must be in the past (though not explicitly validated in code)

### Record Management:
- One personal information record per employee
- Updates existing record if employee already has personal info
- Creates new record if none exists

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

This ensures users can only view/modify personal information for employees within their authorized scope.

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid file format, missing parameters, invalid choice values
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Personal information or company not found
- `500 INTERNAL_SERVER_ERROR`: Server-side errors

---

## Data Privacy Notes

### Sensitive Information:
Personal information contains sensitive data including:
- Date of birth
- Family member names
- Marital status
- Blood group

### Best Practices:
- Limit access to authorized personnel only
- Use appropriate permission levels
- Log all access and modifications
- Ensure secure file upload for bulk operations
- Validate data before storage
- Use HTTPS for all API communications

---

## File Upload Guidelines

### Supported Formats:
- CSV (.csv)
- Excel (.xlsx, .xls)

### File Requirements:
- Must contain all required column headers
- Column names must match template exactly
- Case-sensitive for column names
- First row must be headers

### Data Requirements:
- Remove test/sample data before upload
- Ensure employee IDs exist in system
- Validate choice fields against allowed values
- Use consistent date format (YYYY-MM-DD recommended)
- Leave spouse_name empty for non-married employees

### Performance Considerations:
- Large files (1000+ rows) may take time to process
- All operations are transactional
- Failed row doesn't affect successful rows
- Review error messages for failed rows

---

## Integration Notes

### Related Models:
- **EmployeeBasicInformation**: Parent model (required)
- Links via employee_id field

### Typical Workflow:
1. Create EmployeeBasicInformation first
2. Create EmployeePersonalInformation
3. Optionally bulk upload for multiple employees
4. Update as needed during employee lifecycle

### Validation Dependencies:
- Employee must exist before creating personal info
- Employee must be in user's company/location scope
- Employee must have 'Active' status for bulk uploads


# Employee Educational Information ViewSet Documentation

## Overview
ViewSet for managing employee educational information including academic qualifications, degrees, and certificates. Supports CRUD operations with automatic file cleanup on deletion.

## Endpoints

### Base URL: `api/employee/employee-educational-info/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch educational information for all employees within user's authorized scope.

**Permissions Required:**
- `restricted` with `view` permission

**Returns:**
```json
[
  {
    "employee_id": "EMP001",
    "employee_ssc_institution": "ABC High School",
    "employee_ssc_result": "5.00",
    "employee_ssc_passing_year": "2005",
    "employee_ssc_certificate": "http://example.com/media/certificates/ssc_cert.pdf",
    "employee_hsc_institution": "XYZ College",
    "employee_hsc_result": "5.00",
    "employee_hsc_passing_year": "2007",
    "employee_hsc_certificate": "http://example.com/media/certificates/hsc_cert.pdf",
    "employee_bachelor_institution": "University of ABC",
    "employee_bachelor_subject": "Computer Science",
    "employee_bachelor_result": "3.75",
    "employee_bachelor_passing_year": "2011",
    "employee_bachelor_certificate": "http://example.com/media/certificates/bachelor_cert.pdf",
    ...
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /{pk}/fetch-educational-info/
**Purpose:** Fetch educational information for a single employee by employee ID.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format (e.g., "EMP001")

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_psc_institution": "Primary School Name",
  "employee_psc_result": "A+",
  "employee_psc_passing_year": "2003",
  "employee_psc_certificate": "http://example.com/media/certificates/psc_cert.pdf",
  "employee_jsc_institution": "Junior School Name",
  "employee_jsc_result": "A+",
  "employee_jsc_passing_year": "2005",
  "employee_jsc_certificate": "http://example.com/media/certificates/jsc_cert.pdf",
  "employee_ssc_institution": "ABC High School",
  "employee_ssc_result": "5.00",
  "employee_ssc_passing_year": "2007",
  "employee_ssc_certificate": "http://example.com/media/certificates/ssc_cert.pdf",
  "employee_hsc_institution": "XYZ College",
  "employee_hsc_result": "5.00",
  "employee_hsc_passing_year": "2009",
  "employee_hsc_certificate": "http://example.com/media/certificates/hsc_cert.pdf",
  "employee_diploma_institution": "Technical Institute",
  "employee_diploma_subject": "Engineering",
  "employee_diploma_result": "3.50",
  "employee_diploma_passing_year": "2010",
  "employee_diploma_certificate": "http://example.com/media/certificates/diploma_cert.pdf",
  "employee_bachelor_institution": "University of ABC",
  "employee_bachelor_subject": "Computer Science",
  "employee_bachelor_result": "3.75",
  "employee_bachelor_passing_year": "2013",
  "employee_bachelor_certificate": "http://example.com/media/certificates/bachelor_cert.pdf",
  "employee_master_institution": "Graduate University",
  "employee_master_subject": "Software Engineering",
  "employee_master_result": "3.85",
  "employee_master_passing_year": "2015",
  "employee_master_certificate": "http://example.com/media/certificates/master_cert.pdf",
  "employee_phd_institution": "Research University",
  "employee_phd_subject": "Artificial Intelligence",
  "employee_phd_result": "4.00",
  "employee_phd_passing_year": "2020",
  "employee_phd_certificate": "http://example.com/media/certificates/phd_cert.pdf"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Educational information not found for employee

---

## 3. POST /create/
**Purpose:** Create educational information record for an employee.

**Permissions Required:**
- `employee-list` or `add-employee` with `create` or `update` permission

**Request Body (multipart/form-data):**
```json
{
  "employee_id": "EMP001",
  "employee_ssc_institution": "ABC High School",
  "employee_ssc_result": "5.00",
  "employee_ssc_passing_year": "2007",
  "employee_ssc_certificate": <file>,
  "employee_bachelor_institution": "University of ABC",
  "employee_bachelor_subject": "Computer Science",
  "employee_bachelor_result": "3.75",
  "employee_bachelor_passing_year": "2013",
  "employee_bachelor_certificate": <file>,
  ...
}
```

**Body Parameters:**

All fields are optional except `employee_id`. The model supports 8 levels of education:

**1. PSC (Primary School Certificate):**
- `employee_psc_institution`: School name
- `employee_psc_result`: Result/Grade
- `employee_psc_passing_year`: Passing year
- `employee_psc_certificate`: Certificate file (PDF/Image)

**2. JSC (Junior School Certificate):**
- `employee_jsc_institution`: School name
- `employee_jsc_result`: Result/Grade
- `employee_jsc_passing_year`: Passing year
- `employee_jsc_certificate`: Certificate file (PDF/Image)

**3. SSC (Secondary School Certificate):**
- `employee_ssc_institution`: School/College name
- `employee_ssc_result`: GPA/Grade
- `employee_ssc_passing_year`: Passing year
- `employee_ssc_certificate`: Certificate file (PDF/Image)

**4. HSC (Higher Secondary Certificate):**
- `employee_hsc_institution`: College name
- `employee_hsc_result`: GPA/Grade
- `employee_hsc_passing_year`: Passing year
- `employee_hsc_certificate`: Certificate file (PDF/Image)

**5. Diploma:**
- `employee_diploma_institution`: Institute name
- `employee_diploma_subject`: Major/Subject
- `employee_diploma_result`: CGPA/Grade
- `employee_diploma_passing_year`: Passing year
- `employee_diploma_certificate`: Certificate file (PDF/Image)

**6. Bachelor's Degree:**
- `employee_bachelor_institution`: University name
- `employee_bachelor_subject`: Major/Subject
- `employee_bachelor_result`: CGPA/Grade
- `employee_bachelor_passing_year`: Passing year
- `employee_bachelor_certificate`: Certificate file (PDF/Image)

**7. Master's Degree:**
- `employee_master_institution`: University name
- `employee_master_subject`: Major/Subject
- `employee_master_result`: CGPA/Grade
- `employee_master_passing_year`: Passing year
- `employee_master_certificate`: Certificate file (PDF/Image)

**8. PhD (Doctorate):**
- `employee_phd_institution`: University name
- `employee_phd_subject`: Research field
- `employee_phd_result`: Grade/Status
- `employee_phd_passing_year`: Completion year
- `employee_phd_certificate`: Certificate file (PDF/Image)

**Validation Rules:**
- `employee_id` must exist in the system
- All fields are optional - only provide relevant education levels
- Certificate files should be in standard formats (PDF, JPG, PNG)
- Passing years should be valid 4-digit years
- Results should follow standard grading formats (GPA, percentage, letter grades)

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_ssc_institution": "ABC High School",
  "employee_ssc_result": "5.00",
  "employee_ssc_passing_year": "2007",
  "employee_ssc_certificate": "http://example.com/media/certificates/ssc_cert.pdf",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (invalid employee_id, invalid file format)
- `404 NOT_FOUND`: Employee not found

---

## 4. PUT /{pk}/update/
**Purpose:** Update educational information for an existing employee.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Request Body (multipart/form-data):**
```json
{
  "employee_id": "EMP001",
  "employee_bachelor_institution": "Updated University Name",
  "employee_bachelor_result": "3.80",
  "employee_master_institution": "New Graduate School",
  "employee_master_subject": "Data Science",
  "employee_master_result": "3.90",
  "employee_master_passing_year": "2023",
  "employee_master_certificate": <file>,
  ...
}
```

**Updateable Fields:**
- All education level fields (institution, result, passing_year, certificate)
- Can update individual fields without affecting others
- Can replace certificate files - old files are not automatically deleted on update

**Process:**
1. Retrieves existing educational information
2. Validates updated data
3. Updates specified fields
4. Tracks changes between old and new data
5. Logs update action with change history

**File Handling:**
- Uploading a new certificate replaces the reference but doesn't delete old file
- Old certificate files remain unless explicitly deleted via delete endpoint
- Multiple updates won't create file orphans in database, but may in filesystem

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_bachelor_institution": "Updated University Name",
  "employee_bachelor_result": "3.80",
  "employee_master_institution": "New Graduate School",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Educational information not found

---

## 5. DELETE /{pk}/delete/
**Purpose:** Delete educational information record for an employee with comprehensive certificate file cleanup.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Process:**

1. **Certificate File Cleanup:**
   Checks and deletes all certificate files if they exist:
   - `employee_psc_certificate`: Primary School Certificate
   - `employee_jsc_certificate`: Junior School Certificate
   - `employee_ssc_certificate`: Secondary School Certificate
   - `employee_hsc_certificate`: Higher Secondary Certificate
   - `employee_diploma_certificate`: Diploma Certificate
   - `employee_bachelor_certificate`: Bachelor's Degree Certificate
   - `employee_master_certificate`: Master's Degree Certificate
   - `employee_phd_certificate`: PhD/Doctorate Certificate

2. **Record Deletion:**
   - Permanently deletes the educational information record

**File Deletion Safety:**
- Checks if file exists before attempting deletion
- Verifies file path is valid
- Continues operation even if some files are missing
- All operations are atomic - all files deleted or none

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `404 NOT_FOUND`: Educational information not found

**Important Notes:**
- This only deletes educational information, not the employee record
- All certificate files are permanently removed from filesystem
- Operation is atomic - all operations succeed or all fail
- No orphaned files are left in the system

---

## Education Levels Supported

### Primary & Junior Education:
- **PSC (Primary School Certificate)**: Elementary education
- **JSC (Junior School Certificate)**: Junior secondary education

### Secondary Education:
- **SSC (Secondary School Certificate)**: High school level
- **HSC (Higher Secondary Certificate)**: Pre-university level

### Higher Education:
- **Diploma**: Technical/vocational education
- **Bachelor's Degree**: Undergraduate university degree
- **Master's Degree**: Postgraduate degree
- **PhD**: Doctoral degree/highest academic qualification

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching educational information (fetch_all, fetch_educational_info)
- `CREATE`: Creating new educational information records
- `UPDATE`: Updating educational information
- `DELETE`: Deleting educational information records

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeeEducationalInformation)
- Record ID (employee_id or 'all')
- Changes made (before/after for updates)
- Timestamp

---

## Business Rules

### Record Management:
- One educational information record per employee
- All education levels are optional
- Employees can have any combination of education levels
- Not all levels need to be filled

### Certificate Files:
- Supported formats: PDF, JPG, JPEG, PNG (check serializer for exact formats)
- Files stored according to model's upload_to configuration
- Files physically deleted on record deletion
- Replacing files during update doesn't auto-delete old files

### Data Validation:
- Passing years should be 4-digit years
- Results can be in various formats (GPA, percentage, letter grades)
- Institution names should be official names
- Subjects should be standard academic fields

### Educational Progression:
- No validation for logical progression (e.g., can have PhD without Bachelor)
- System allows flexible data entry
- Validation should be handled at application level if needed

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

This ensures users can only view/modify educational information for employees within their authorized scope.

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid file format, missing employee reference
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Educational information or employee not found
- `500 INTERNAL_SERVER_ERROR`: Server-side errors

---

## File Management Guidelines

### Certificate Upload:
- **File Size**: Check system limits (typically 5-10 MB)
- **File Types**: PDF preferred, images (JPG, PNG) acceptable
- **Naming**: Use descriptive names (e.g., "john_doe_bachelor_cert.pdf")
- **Quality**: Ensure certificates are readable and official

### Storage Considerations:
- Certificates stored in designated media directory
- File paths stored in database
- Regular backup recommended
- Consider cloud storage for production

### Security:
- Certificates contain sensitive personal data
- Access restricted to authorized personnel
- Files should be served over HTTPS
- Consider encryption for stored files

---

## Integration Notes

### Related Models:
- **EmployeeBasicInformation**: Parent model (required)
- Links via employee_id field

### Typical Workflow:
1. Create EmployeeBasicInformation first
2. Create EmployeeEducationalInformation with relevant education levels
3. Upload certificates as files
4. Update as employee gains new qualifications
5. Delete when employee leaves organization (cleanup with employee deletion)

### Data Dependencies:
- Employee must exist before creating educational info
- Employee must be in user's company/location scope
- One-to-one relationship with employee

---


## Data Privacy & Compliance

### Sensitive Information:
Educational records are considered personal data and may include:
- Academic performance (grades/results)
- Institution names
- Educational certificates (official documents)
- Timeline of education

### Compliance Considerations:
- GDPR/data protection compliance required
- Obtain consent for certificate storage
- Right to access: employees can request their records
- Right to erasure: implement proper deletion
- Data minimization: collect only necessary information

### Access Control:
- Restrict access to HR and authorized personnel
- Implement role-based permissions
- Log all access and modifications
- Encrypt sensitive files at rest
- Use secure protocols (HTTPS) for transmission


# Employee Work Experience ViewSet Documentation

## Overview
ViewSet for managing employee work experience information including previous employment history, organizations, positions, and experience certificates. Supports CRUD operations with automatic file cleanup on deletion.

## Endpoints

### Base URL: `api/employee/employee-work-experience/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch work experience information for all employees within user's authorized scope.

**Permissions Required:**
- `restricted` with `view` permission

**Returns:**
```json
[
  {
    "employee_id": "EMP001",
    "employee_previous_organization_name": "Tech Corp Inc.",
    "employee_previous_organization_designation": "Software Engineer",
    "employee_previous_organization_department": "Engineering",
    "employee_previous_organization_joining_date": "2018-01-15",
    "employee_previous_organization_leaving_date": "2020-12-31",
    "employee_previous_organization_duration": "2 years 11 months",
    "employee_previous_organization_responsibilities": "Developed web applications...",
    "employee_previous_organization_experience_certificate": "http://example.com/media/certificates/experience_cert.pdf",
    "employee_total_years_of_experience": "5.5"
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /{pk}/fetch-work-experience/
**Purpose:** Fetch work experience information for a single employee by employee ID.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format (e.g., "EMP001")

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_previous_organization_name": "Tech Corp Inc.",
  "employee_previous_organization_designation": "Senior Software Engineer",
  "employee_previous_organization_department": "Engineering",
  "employee_previous_organization_joining_date": "2018-01-15",
  "employee_previous_organization_leaving_date": "2020-12-31",
  "employee_previous_organization_duration": "2 years 11 months",
  "employee_previous_organization_responsibilities": "Led development team of 5 engineers, architected microservices...",
  "employee_previous_organization_reason_for_leaving": "Career advancement",
  "employee_previous_organization_supervisor_name": "John Manager",
  "employee_previous_organization_supervisor_contact": "+1234567890",
  "employee_previous_organization_experience_certificate": "http://example.com/media/certificates/experience_cert.pdf",
  "employee_total_years_of_experience": "5.5",
  "employee_relevant_skills": "Python, Django, React, AWS"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Work experience information not found for employee

---

## 3. POST /create/
**Purpose:** Create work experience information record for an employee.

**Permissions Required:**
- `employee-list` or `add-employee` with `create` or `update` permission

**Request Body (multipart/form-data):**
```json
{
  "employee_id": "EMP001",
  "employee_previous_organization_name": "Tech Corp Inc.",
  "employee_previous_organization_designation": "Software Engineer",
  "employee_previous_organization_department": "Engineering",
  "employee_previous_organization_joining_date": "2018-01-15",
  "employee_previous_organization_leaving_date": "2020-12-31",
  "employee_previous_organization_responsibilities": "Developed web applications using Django and React...",
  "employee_previous_organization_reason_for_leaving": "Better opportunity",
  "employee_previous_organization_supervisor_name": "John Manager",
  "employee_previous_organization_supervisor_contact": "+1234567890",
  "employee_previous_organization_experience_certificate": <file>,
  "employee_total_years_of_experience": "5.5",
  "employee_relevant_skills": "Python, Django, React, AWS, Docker"
}
```

**Body Parameters:**

**Required:**
- `employee_id`: Employee ID (must exist in system)

**Previous Organization Details (Optional but recommended):**
- `employee_previous_organization_name`: Name of previous company/organization
- `employee_previous_organization_designation`: Job title/position held
- `employee_previous_organization_department`: Department name
- `employee_previous_organization_joining_date`: Employment start date (YYYY-MM-DD)
- `employee_previous_organization_leaving_date`: Employment end date (YYYY-MM-DD)
- `employee_previous_organization_duration`: Duration of employment (auto-calculated or manual entry)
- `employee_previous_organization_responsibilities`: Job duties and responsibilities (text)
- `employee_previous_organization_reason_for_leaving`: Reason for leaving the organization
- `employee_previous_organization_supervisor_name`: Name of direct supervisor/manager
- `employee_previous_organization_supervisor_contact`: Supervisor's contact number/email
- `employee_previous_organization_experience_certificate`: Experience certificate file (PDF/Image)

**Summary Information (Optional):**
- `employee_total_years_of_experience`: Total years of professional experience (decimal/float)
- `employee_relevant_skills`: Comma-separated list or text of relevant skills

**Validation Rules:**
- `employee_id` must exist in the system
- Date formats should be YYYY-MM-DD
- Leaving date should be after joining date (if both provided)
- Experience certificate should be in standard formats (PDF, JPG, PNG)
- Total years of experience should be a positive number

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_previous_organization_name": "Tech Corp Inc.",
  "employee_previous_organization_designation": "Software Engineer",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (invalid employee_id, invalid dates, invalid file format)
- `404 NOT_FOUND`: Employee not found

---

## 4. PUT /{pk}/update/
**Purpose:** Update work experience information for an existing employee.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Request Body (multipart/form-data):**
```json
{
  "employee_id": "EMP001",
  "employee_previous_organization_name": "Updated Tech Corp Inc.",
  "employee_previous_organization_designation": "Senior Software Engineer",
  "employee_previous_organization_responsibilities": "Updated responsibilities...",
  "employee_total_years_of_experience": "6.0",
  "employee_relevant_skills": "Python, Django, React, AWS, Kubernetes",
  "employee_previous_organization_experience_certificate": <file>
}
```

**Updateable Fields:**
- All work experience fields can be updated
- Can update individual fields without affecting others
- Can replace experience certificate file
- Old certificate file is not automatically deleted on update

**Process:**
1. Retrieves existing work experience information
2. Validates updated data
3. Updates specified fields
4. Tracks changes between old and new data
5. Logs update action with change history

**File Handling:**
- Uploading a new certificate replaces the reference but doesn't delete old file
- Old certificate files remain unless explicitly deleted via delete endpoint
- Multiple updates won't create file orphans in database, but may in filesystem

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_previous_organization_name": "Updated Tech Corp Inc.",
  "employee_previous_organization_designation": "Senior Software Engineer",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Work experience information not found

---

## 5. DELETE /{pk}/delete/
**Purpose:** Delete work experience information record for an employee with certificate file cleanup.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Process:**

1. **Certificate File Cleanup:**
   - Checks if `employee_previous_organization_experience_certificate` exists
   - Verifies file path is valid
   - Physically deletes the certificate file from filesystem

2. **Record Deletion:**
   - Permanently deletes the work experience information record

**File Deletion Safety:**
- Checks if file exists before attempting deletion
- Verifies file path is valid
- Continues operation even if file is missing
- Operation is atomic - file deleted and record deleted together

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `404 NOT_FOUND`: Work experience information not found

**Important Notes:**
- This only deletes work experience information, not the employee record
- Experience certificate file is permanently removed from filesystem
- Operation is atomic - all operations succeed or all fail
- No orphaned files are left in the system

---

## Work Experience Data Structure

### Organization Details:
Captures comprehensive information about previous employment:
- **Organization Name**: Company/institution name
- **Designation**: Job title/position
- **Department**: Organizational unit/team
- **Employment Period**: Joining and leaving dates with duration
- **Responsibilities**: Detailed job duties and achievements
- **Reason for Leaving**: Context for career transition
- **Supervisor Information**: Reference contact details

### Supporting Documentation:
- **Experience Certificate**: Official proof of employment
- Typically includes: dates, designation, and organization letterhead

### Summary Information:
- **Total Experience**: Cumulative years across all employers
- **Relevant Skills**: Technical and professional competencies gained

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching work experience information (fetch_all, fetch_work_experience)
- `CREATE`: Creating new work experience records
- `UPDATE`: Updating work experience information
- `DELETE`: Deleting work experience records

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeeWorkExperience)
- Record ID (employee_id or 'all')
- Changes made (before/after for updates)
- Timestamp

---

## Business Rules

### Record Management:
- One work experience record per employee
- Record can contain information about most recent or most relevant previous employer
- For multiple previous employers, consider using a related model (not shown in this ViewSet)

### Date Validation:
- Leaving date should be after or equal to joining date
- Dates should be in the past (current employment tracked in EmployeeBasicInformation)
- Duration can be auto-calculated from dates

### Experience Certificate:
- Official document from previous employer
- Should contain: employment dates, designation, responsibilities
- Usually on company letterhead with authorized signature
- Supported formats: PDF, JPG, JPEG, PNG

### Total Experience Calculation:
- Can include time from multiple employers
- Typically calculated in years (decimal format)
- May include internships or part-time work depending on policy
- Should be verified against employment dates

### Skills Documentation:
- List technical and professional skills
- Can be comma-separated or free text
- Should align with responsibilities and designation
- Useful for internal transfers and career development

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

This ensures users can only view/modify work experience information for employees within their authorized scope.

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid dates, invalid file format, missing employee reference
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Work experience information or employee not found
- `500 INTERNAL_SERVER_ERROR`: Server-side errors

---

## File Management Guidelines

### Experience Certificate Upload:
- **File Size**: Check system limits (typically 5-10 MB)
- **File Types**: PDF strongly preferred, images (JPG, PNG) acceptable
- **Naming**: Use descriptive names (e.g., "john_doe_techcorp_experience.pdf")
- **Quality**: Ensure certificate is readable and on official letterhead

### Storage Considerations:
- Certificates stored in designated media directory
- File paths stored in database
- Regular backup recommended
- Consider cloud storage for production

### Security:
- Experience certificates contain sensitive employment data
- Access restricted to authorized HR personnel
- Files should be served over HTTPS
- Consider encryption for stored files
- Verify authenticity before accepting

---

## Integration Notes

### Related Models:
- **EmployeeBasicInformation**: Parent model (required)
- Links via employee_id field

### Typical Workflow:
1. Create EmployeeBasicInformation first
2. During employee onboarding, collect previous employment details
3. Create EmployeeWorkExperience with organization details
4. Upload experience certificate as verification
5. Update as needed during employee tenure
6. Delete when employee leaves organization (cleanup with employee deletion)

### Data Dependencies:
- Employee must exist before creating work experience info
- Employee must be in user's company/location scope
- One-to-one relationship with employee (current implementation)

### Verification Process:
- HR should verify employment dates with certificate
- Contact supervisor for reference check if needed
- Validate total years of experience claim
- Cross-check with resume/CV

---

## Best Practices

### Data Entry:
- Collect information during onboarding
- Request official experience certificates
- Verify employment dates
- Document supervisor contact for reference
- Note reason for leaving for internal records

### Certificate Management:
- Request certificates on company letterhead
- Verify authenticity of certificates
- Scan at high resolution (PDF preferred)
- Use consistent naming conventions
- Store original physical copies separately

### Record Maintenance:
- Update if employee provides additional certificates
- Verify information during probation period
- Archive certificates when employee leaves
- Maintain confidentiality of previous employer info

### Skills Tracking:
- Keep skills list updated
- Use standardized skill names
- Include both technical and soft skills
- Link to training and certifications
- Use for internal mobility and succession planning

### Reference Management:
- Keep supervisor contact information current
- Document relationship with supervisor
- Note if reference check was completed
- Respect privacy and confidentiality

---

## Data Privacy & Compliance

### Sensitive Information:
Work experience records contain personal employment data including:
- Previous employer names
- Employment dates and duration
- Job responsibilities and performance
- Supervisor contact information
- Reasons for leaving
- Official employment certificates

### Compliance Considerations:
- **GDPR/Data Protection**: Work history is personal data
- **Consent**: Obtain consent for storing and verifying employment history
- **Right to Access**: Employees can request their work experience records
- **Right to Erasure**: Implement proper deletion procedures
- **Data Minimization**: Collect only necessary employment information
- **Verification**: Document verification of employment claims

### Reference Check Guidelines:
- Obtain employee consent before contacting references
- Document reference check results separately
- Respect previous employer confidentiality
- Follow local labor laws regarding reference checks
- Store reference information securely

### Access Control:
- Restrict access to HR and hiring managers
- Implement role-based permissions
- Log all access and modifications
- Encrypt sensitive files at rest
- Use secure protocols (HTTPS) for transmission

### Retention Policies:
- Define retention period for work experience records
- Delete/archive when no longer needed
- Comply with local employment law requirements
- Document retention and deletion procedures

---

## Use Cases

### During Hiring:
- Collect previous employment information
- Verify experience claims with certificates
- Contact references for verification
- Assess relevant skills and experience
- Determine appropriate compensation level

### During Employment:
- Reference for internal promotions
- Skills inventory for project assignments
- Career development planning
- Succession planning
- Compensation reviews

### Background Verification:
- Verify employment dates and designation
- Confirm responsibilities and achievements
- Contact supervisors for reference
- Validate experience certificate authenticity
- Check for employment gaps

### Exit Process:
- Archive work experience records
- Update with final information
- Provide references if requested
- Maintain for future reference checks
- Comply with data retention policies

---

# Employee Nationality Information ViewSet Documentation

## Overview
ViewSet for managing employee nationality and identification information including passport details, national ID, citizenship status, and related documents. Supports CRUD operations with automatic file cleanup on deletion.

## Endpoints

### Base URL: `api/employee/employee-nationality-info/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch nationality information for all employees within user's authorized scope.

**Permissions Required:**
- `restricted` with `view` permission

**Returns:**
```json
[
  {
    "employee_id": "EMP001",
    "employee_nationality": "Bangladeshi",
    "employee_national_id_number": "1234567890123",
    "employee_national_id_issue_date": "2015-01-15",
    "employee_national_id_expiry_date": null,
    "employee_national_id_scanned_copy": "http://example.com/media/documents/nid_copy.pdf",
    "employee_passport_number": "AB1234567",
    "employee_passport_issue_date": "2020-06-01",
    "employee_passport_expiry_date": "2030-06-01",
    "employee_passport_issue_place": "Dhaka",
    "employee_passport_scanned_copy": "http://example.com/media/documents/passport_copy.pdf",
    "employee_dual_nationality": false,
    "employee_second_nationality": null,
    "employee_other_nationality_document": null
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /{pk}/fetch-nationality-info/
**Purpose:** Fetch nationality information for a single employee by employee ID.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format (e.g., "EMP001")

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_nationality": "Bangladeshi",
  "employee_national_id_number": "1234567890123",
  "employee_national_id_issue_date": "2015-01-15",
  "employee_national_id_expiry_date": null,
  "employee_national_id_scanned_copy": "http://example.com/media/documents/nid_copy.pdf",
  "employee_passport_number": "AB1234567",
  "employee_passport_issue_date": "2020-06-01",
  "employee_passport_expiry_date": "2030-06-01",
  "employee_passport_issue_place": "Dhaka",
  "employee_passport_scanned_copy": "http://example.com/media/documents/passport_copy.pdf",
  "employee_visa_type": "Work Visa",
  "employee_visa_number": "WV123456",
  "employee_visa_issue_date": "2023-01-01",
  "employee_visa_expiry_date": "2025-12-31",
  "employee_dual_nationality": true,
  "employee_second_nationality": "Canadian",
  "employee_other_nationality_document": "http://example.com/media/documents/second_passport.pdf",
  "employee_birth_country": "Bangladesh",
  "employee_residence_country": "Bangladesh"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Nationality information not found for employee

---

## 3. POST /create/
**Purpose:** Create nationality information record for an employee.

**Permissions Required:**
- `employee-list` or `add-employee` with `create` or `update` permission

**Request Body (multipart/form-data):**
```json
{
  "employee_id": "EMP001",
  "employee_nationality": "Bangladeshi",
  "employee_national_id_number": "1234567890123",
  "employee_national_id_issue_date": "2015-01-15",
  "employee_national_id_expiry_date": null,
  "employee_national_id_scanned_copy": <file>,
  "employee_passport_number": "AB1234567",
  "employee_passport_issue_date": "2020-06-01",
  "employee_passport_expiry_date": "2030-06-01",
  "employee_passport_issue_place": "Dhaka",
  "employee_passport_scanned_copy": <file>,
  "employee_dual_nationality": false,
  "employee_birth_country": "Bangladesh",
  "employee_residence_country": "Bangladesh"
}
```

**Body Parameters:**

**Required:**
- `employee_id`: Employee ID (must exist in system)

**Nationality Information:**
- `employee_nationality` (recommended): Primary citizenship/nationality
- `employee_dual_nationality` (boolean): Indicates if employee holds dual citizenship
- `employee_second_nationality`: Secondary citizenship (required if dual_nationality is true)
- `employee_birth_country`: Country of birth
- `employee_residence_country`: Current country of residence

**National ID / Identity Card:**
- `employee_national_id_number`: National ID/Identity card number
- `employee_national_id_issue_date`: Date ID was issued (YYYY-MM-DD)
- `employee_national_id_expiry_date`: Expiry date if applicable (YYYY-MM-DD), null for permanent IDs
- `employee_national_id_scanned_copy`: Scanned copy of national ID (PDF/Image)

**Passport Information:**
- `employee_passport_number`: Passport number
- `employee_passport_issue_date`: Issue date (YYYY-MM-DD)
- `employee_passport_expiry_date`: Expiry date (YYYY-MM-DD)
- `employee_passport_issue_place`: City/country where passport was issued
- `employee_passport_scanned_copy`: Scanned copy of passport (PDF/Image)

**Visa Information (for foreign employees):**
- `employee_visa_type`: Type of visa (e.g., Work Visa, Student Visa, Tourist Visa)
- `employee_visa_number`: Visa number
- `employee_visa_issue_date`: Visa issue date (YYYY-MM-DD)
- `employee_visa_expiry_date`: Visa expiry date (YYYY-MM-DD)

**Additional Documentation:**
- `employee_other_nationality_document`: Additional documents (second passport, citizenship certificate, etc.)

**Validation Rules:**
- `employee_id` must exist in the system
- Date formats should be YYYY-MM-DD
- Expiry dates should be after issue dates
- National ID and passport numbers should follow country-specific formats
- If dual_nationality is true, second_nationality should be provided
- Document files should be in standard formats (PDF, JPG, PNG)

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_nationality": "Bangladeshi",
  "employee_national_id_number": "1234567890123",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (invalid employee_id, invalid dates, invalid file format)
- `404 NOT_FOUND`: Employee not found

---

## 4. PUT /{pk}/update/
**Purpose:** Update nationality information for an existing employee.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Request Body (multipart/form-data):**
```json
{
  "employee_id": "EMP001",
  "employee_passport_expiry_date": "2032-06-01",
  "employee_passport_scanned_copy": <file>,
  "employee_visa_expiry_date": "2026-12-31",
  "employee_residence_country": "United Arab Emirates"
}
```

**Updateable Fields:**
- All nationality and identification fields can be updated
- Can update individual fields without affecting others
- Can replace document files (passport, national ID, other documents)
- Old document files are not automatically deleted on update

**Common Update Scenarios:**
- Passport renewal (update expiry date and upload new scan)
- Visa extension (update visa expiry date)
- Address change (update residence country)
- Second nationality acquisition (set dual_nationality to true, add second_nationality)
- National ID renewal (update expiry date and upload new scan)

**Process:**
1. Retrieves existing nationality information
2. Validates updated data
3. Updates specified fields
4. Tracks changes between old and new data
5. Logs update action with change history

**File Handling:**
- Uploading a new document replaces the reference but doesn't delete old file
- Old document files remain unless explicitly deleted via delete endpoint
- Multiple updates won't create file orphans in database, but may in filesystem

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_passport_expiry_date": "2032-06-01",
  "employee_visa_expiry_date": "2026-12-31",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Nationality information not found

---

## 5. DELETE /{pk}/delete/
**Purpose:** Delete nationality information record for an employee with comprehensive document file cleanup.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Process:**

1. **Document File Cleanup:**
   Checks and deletes all document files if they exist:
   - `employee_passport_scanned_copy`: Passport document
   - `employee_national_id_scanned_copy`: National ID/Identity card
   - `employee_other_nationality_document`: Additional nationality documents (second passport, citizenship certificates, etc.)

2. **Record Deletion:**
   - Permanently deletes the nationality information record

**File Deletion Safety:**
- Checks if file exists before attempting deletion
- Verifies file path is valid
- Continues operation even if some files are missing
- All operations are atomic - all files deleted or none

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `404 NOT_FOUND`: Nationality information not found

**Important Notes:**
- This only deletes nationality information, not the employee record
- All identification documents are permanently removed from filesystem
- Operation is atomic - all operations succeed or all fail
- No orphaned files are left in the system

---

## Nationality & Identification Types

### Primary Documents:

**National ID / Identity Card:**
- Government-issued identification card
- Unique identification number
- May be permanent or have expiry date
- Required for citizens in most countries
- Examples: NID (Bangladesh), Aadhaar (India), SSN (USA)

**Passport:**
- International travel document
- Issued by national government
- Has issue and expiry dates (typically 5-10 years validity)
- Contains personal information and photo
- Required for international travel

**Visa:**
- Permission to enter/stay in foreign country
- Stamped in passport or electronic
- Various types: Work, Student, Tourist, Business
- Has specific validity period
- May have restrictions and conditions

### Nationality Status:

**Single Nationality:**
- Citizen of one country only
- Most common scenario
- Simple documentation requirements

**Dual Nationality / Dual Citizenship:**
- Citizen of two countries simultaneously
- Requires documentation from both countries
- May have two passports
- Subject to laws of both countries

**Multiple Nationalities:**
- Citizen of more than two countries
- Rare but possible in some jurisdictions
- Complex documentation requirements

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching nationality information (fetch_all, fetch_nationality_info)
- `CREATE`: Creating new nationality information records
- `UPDATE`: Updating nationality information
- `DELETE`: Deleting nationality information records

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeeNationalityInformation)
- Record ID (employee_id or 'all')
- Changes made (before/after for updates)
- Timestamp

**Audit Importance:**
- Nationality information is highly sensitive
- Changes should be tracked for compliance
- Access should be logged for security
- Updates may require approval workflows

---

## Business Rules

### Record Management:
- One nationality information record per employee
- All fields are optional except employee_id
- Update as documents are renewed or status changes
- Maintain historical records if required by policy

### Document Validity:
- Monitor passport expiry dates
- Track visa expiration for foreign employees
- Alert HR when documents are expiring
- Ensure compliance with immigration laws

### Dual Nationality:
- Set dual_nationality flag to true
- Specify both nationalities
- Upload documents for both citizenships
- Consider tax and legal implications

### Foreign Employees:
- Require visa information
- Track work permit validity
- Monitor immigration status
- Ensure legal right to work

### Document Verification:
- Verify authenticity of documents
- Check against government databases where possible
- Maintain copies of original documents
- Update when documents are renewed

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

This ensures users can only view/modify nationality information for employees within their authorized scope.

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid dates, invalid file format, missing employee reference
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Nationality information or employee not found
- `500 INTERNAL_SERVER_ERROR`: Server-side errors

---

## File Management Guidelines

### Document Upload Requirements:

**Passport:**
- **Required Pages**: Bio-data page with photo
- **File Format**: PDF preferred, high-resolution JPG/PNG acceptable
- **Quality**: Clear, readable, all text visible
- **Size**: Typically 2-5 MB
- **Color**: Color scan preferred

**National ID:**
- **Sides**: Both front and back if applicable
- **File Format**: PDF or image
- **Quality**: Clear, readable, no blur
- **Size**: 1-3 MB per side
- **Validity**: Check expiry date if applicable

**Other Documents:**
- Citizenship certificates
- Second passports for dual nationals
- Birth certificates if required
- Naturalization documents
- Visa documents

### Storage Considerations:
- Documents stored in designated secure directory
- File paths stored in database
- Regular backup essential (contains critical ID documents)
- Consider encrypted storage
- Implement access controls

### Security:
- Nationality documents are highly sensitive personally identifiable information (PII)
- Access strictly restricted to authorized HR personnel
- Files must be served over HTTPS only
- Implement encryption at rest
- Audit all access to documents
- Secure deletion when no longer needed

---

## Integration Notes

### Related Models:
- **EmployeeBasicInformation**: Parent model (required)
- Links via employee_id field

### Typical Workflow:
1. Create EmployeeBasicInformation first
2. During employee onboarding, collect nationality and ID documents
3. Create EmployeeNationalityInformation with document details
4. Upload scanned copies of passport, national ID
5. Update when documents are renewed (passport, visa)
6. Monitor expiry dates and alert for renewals
7. Delete when employee leaves organization (cleanup with employee deletion)

### Data Dependencies:
- Employee must exist before creating nationality info
- Employee must be in user's company/location scope
- One-to-one relationship with employee

### Compliance Integration:
- Immigration compliance system
- Tax reporting systems (for nationality-based tax rules)
- Background check services
- Government reporting (foreign employee statistics)

---

## Best Practices

### Data Entry:
- Collect during onboarding process
- Request original documents for verification
- Scan at high resolution (300 DPI minimum)
- Verify document authenticity
- Record document numbers accurately
- Note issue and expiry dates

### Document Management:
- Keep scanned copies and originals separate
- Use PDF format for multi-page documents
- Implement version control for document updates
- Name files descriptively (e.g., "EMP001_passport_2024.pdf")
- Archive old documents when renewed

### Expiry Monitoring:
- Set up alerts for expiring documents (90, 60, 30 days before)
- Track visa expiry dates closely
- Remind employees to renew passports
- Ensure work authorization remains valid
- Document renewal attempts

### Dual Nationality:
- Request both passports if applicable
- Note primary nationality for official records
- Consider tax implications
- Document any restrictions or conditions
- Verify legal right to work in employment country

### Foreign Employees:
- Verify visa type allows employment
- Track work permit validity
- Ensure immigration compliance
- Monitor visa conditions and restrictions
- Maintain copies of all immigration documents
- Prepare for visa renewals in advance

---

## Data Privacy & Compliance

### Sensitive Information:
Nationality information contains highly sensitive PII including:
- Passport numbers and details
- National ID numbers
- Visa information
- Citizenship status
- Birth country
- Scanned identity documents

### Compliance Considerations:

**Data Protection (GDPR/Local Laws):**
- Nationality and ID information is special category personal data
- Explicit consent required for collection and storage
- Purpose limitation: collect only for employment purposes
- Right to access: employees can request their nationality records
- Right to erasure: implement secure deletion
- Data minimization: collect only necessary documents

**Immigration Compliance:**
- Verify right to work in country of employment
- Maintain I-9 or equivalent documentation
- Report foreign employee statistics if required
- Comply with visa sponsorship requirements
- Keep records for audit purposes

**Tax Compliance:**
- Nationality affects tax residency
- Report foreign national employees to tax authorities
- Withhold taxes according to nationality/residency rules
- Maintain documentation for tax audits

**Security Requirements:**
- Encrypt documents at rest and in transit
- Implement strong access controls
- Audit all access to documents
- Secure disposal when no longer needed
- Protect against identity theft

### Access Control:
- Restrict to HR staff and authorized personnel only
- Implement role-based access control (RBAC)
- Log all document access and downloads
- Use multi-factor authentication for access
- Periodic access reviews

### Retention Policies:
- Define retention period (typically duration of employment + X years)
- Comply with immigration record-keeping requirements
- Comply with tax authority requirements
- Securely delete/destroy after retention period
- Document retention and deletion procedures

---

## Use Cases

### Employee Onboarding:
- Collect nationality and identification documents
- Verify right to work
- Create nationality information record
- Upload scanned documents
- Verify document authenticity

### Immigration Management:
- Track visa expiry dates
- Monitor work authorization status
- Initiate visa renewal processes
- Maintain compliance with immigration laws
- Prepare for immigration audits

### Document Renewal:
- Monitor passport expiry
- Alert employees to renew
- Update record with new document details
- Upload new scanned copies
- Archive old documents

### Compliance Reporting:
- Generate foreign employee reports
- Provide data for immigration audits
- Support tax reporting requirements
- Respond to government inquiries

### Employee Verification:
- Verify identity for background checks
- Confirm right to work
- Validate travel authorization
- Support visa applications
- Provide employment verification letters

---

## Alert & Monitoring System

### Expiry Alerts:
Implement automated alerts for:
- Passport expiring in 6 months (for renewal)
- Visa expiring in 90 days (critical for work authorization)
- National ID expiring (if applicable)
- Work permit expiring

### Compliance Monitoring:
- Foreign employees without valid work authorization
- Missing required documents
- Incomplete nationality information
- Document verification pending

### Dashboard Metrics:
- Number of foreign employees by nationality
- Upcoming visa expirations
- Employees with dual nationality
- Documents pending renewal
- Incomplete nationality records

---

## Performance Considerations

### File Operations:
- Large document files may slow uploads
- Implement file size limits (5-10 MB recommended)
- Consider compression for storage efficiency
- Use asynchronous upload for better UX

### Data Retrieval:
- Use select_related for efficient queries
- Cache frequently accessed records
- Implement pagination for large result sets
- Lazy load document files (don't fetch unless needed)

### Bulk Operations:
- Consider implementing bulk update for document renewals
- Batch process expiry notifications
- Use background jobs for document processing

---




# Employee Contact Information ViewSet Documentation

## Overview
ViewSet for managing employee contact information including phone numbers, email addresses, and physical addresses. Supports individual CRUD operations and bulk upload via Excel/CSV files.

## Endpoints

### Base URL: `api/employee/employee-contact-info/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch contact information for all employees within user's authorized scope.

**Permissions Required:**
- `restricted` with `view` permission

**Returns:**
```json
[
  {
    "employee_id": "EMP001",
    "employee_personal_contact_no": "+1234567890",
    "employee_alternative_contact_no": "+0987654321",
    "employee_office_contact_no": "+1111111111",
    "employee_personal_email": "john.doe@email.com",
    "employee_office_email": "john.doe@company.com",
    "employee_present_address": "123 Main St, City, State, 12345",
    "employee_permanent_address": "456 Home St, Hometown, State, 67890"
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /{pk}/fetch-contact-info/
**Purpose:** Fetch contact information for a single employee by employee ID.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format (e.g., "EMP001")

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_personal_contact_no": "+1234567890",
  "employee_alternative_contact_no": "+0987654321",
  "employee_office_contact_no": "+1111111111",
  "employee_personal_email": "john.doe@email.com",
  "employee_office_email": "john.doe@company.com",
  "employee_present_address": "123 Main St, City, State, 12345",
  "employee_permanent_address": "456 Home St, Hometown, State, 67890"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Contact information not found for employee

---

## 3. POST /create/
**Purpose:** Create contact information record for an employee.

**Permissions Required:**
- `employee-list` or `add-employee` with `create` or `update` permission

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "employee_personal_contact_no": "+1234567890",
  "employee_alternative_contact_no": "+0987654321",
  "employee_office_contact_no": "+1111111111",
  "employee_personal_email": "john.doe@email.com",
  "employee_office_email": "john.doe@company.com",
  "employee_present_address": "123 Main St, City, State, 12345",
  "employee_permanent_address": "456 Home St, Hometown, State, 67890"
}
```

**Body Parameters:**
- `employee_id` (required): Employee ID - must exist in system
- `employee_personal_contact_no` (required): Personal phone number
- `employee_alternative_contact_no` (optional): Alternative contact number
- `employee_office_contact_no` (optional): Office phone number
- `employee_personal_email` (required): Personal email address
- `employee_office_email` (optional): Office email address
- `employee_present_address` (required): Current residential address
- `employee_permanent_address` (required): Permanent/home address

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_personal_contact_no": "+1234567890",
  "employee_personal_email": "john.doe@email.com",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (invalid employee_id, missing required fields, invalid email format)

---

## 4. PUT /{pk}/update/
**Purpose:** Update contact information for an existing employee.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "employee_personal_contact_no": "+1234567890",
  "employee_office_email": "john.doe@newcompany.com",
  "employee_present_address": "789 New St, City, State, 54321"
}
```

**Process:**
1. Retrieves existing contact information
2. Validates updated data
3. Updates specified fields
4. Tracks changes between old and new data
5. Logs update action with change history

**Returns:**
```json
{
  "employee_id": "EMP001",
  "employee_personal_contact_no": "+1234567890",
  "employee_office_email": "john.doe@newcompany.com",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Contact information not found

---

## 5. DELETE /{pk}/delete/
**Purpose:** Delete contact information record for an employee.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `404 NOT_FOUND`: Contact information not found

---

## 6. GET /contact-information-bulk-template-download/
**Purpose:** Download Excel template for bulk contact information upload.

**Permissions Required:**
- `employee-list` with `create` permission

**Template Structure:**

**Headers (Row 1):**
- `employee_id`
- `employee_personal_contact_no`
- `employee_alternative_contact_no`
- `employee_office_contact_no`
- `employee_personal_email`
- `employee_office_email`
- `employee_present_address`
- `employee_permanent_address`

**Sample Data (Row 2):**
- `EMP001`, `+1234567890`, `+0987654321`, `+1111111111`, `john.doe@email.com`, `john.doe@company.com`, `123 Main St, City, State, 12345`, `456 Home St, Hometown, State, 67890`

**Instructions (Row 4 onwards):**
- Required fields: employee_id, employee_personal_contact_no, employee_personal_email, employee_present_address, employee_permanent_address
- Optional fields: employee_alternative_contact_no, employee_office_contact_no, employee_office_email
- Email format: valid email address (e.g., user@domain.com)
- Phone format: include country code if international

**Returns:**
- Excel file download with filename: `contact_information_template.xlsx`
- Content-Type: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`

---

## 7. POST /contact-information-bulk-upload/
**Purpose:** Bulk upload employee contact information from CSV or Excel file.

**Permissions Required:**
- `employee-list` with `create` permission

**Query Parameters:**
- `company_id` (required): Company ID for employee filtering

**Body (multipart/form-data):**
- `file`: CSV or Excel file (.csv, .xlsx, .xls) (required)

**Process:**

1. **File Validation:**
   - Validates company exists
   - Validates file format (CSV or Excel)
   - Loads file into DataFrame

2. **Data Cleaning:**
   - Removes comment rows (starting with #)
   - Removes empty rows (null employee_id)
   - Filters for active employees in specified company

3. **Per-Row Validation:**
   
   **Required Fields:**
   - `employee_personal_contact_no`: Must be provided
   - `employee_personal_email`: Must be provided and valid email format
   - `employee_present_address`: Must be provided
   - `employee_permanent_address`: Must be provided

   **Email Validation:**
   - Pattern: `^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$`
   - Applied to both personal and office emails (if provided)

   **Employee Validation:**
   - Employee must exist in company
   - Employee must have 'Active' status
   - Employee must be in user's accessible scope

4. **Record Creation/Update:**
   - Creates new record if doesn't exist
   - Updates existing record if already exists
   - Uses `get_or_create` for atomic operations

**CSV/Excel Format:**

**Required Columns:**
```
employee_id | employee_personal_contact_no | employee_personal_email | employee_present_address | employee_permanent_address
```

**Optional Columns:**
```
employee_alternative_contact_no | employee_office_contact_no | employee_office_email
```

**Example Rows:**
```
EMP001 | +1234567890 | john.doe@email.com | 123 Main St, City | 456 Home St, Hometown
EMP002 | +0987654321 | jane.smith@email.com | 789 Oak Ave, Town | 321 Pine Rd, Village
```

**Returns:**
```json
{
  "total_rows": 50,
  "successful": 45,
  "failed": 5,
  "errors": [
    "Row 3: Employee EMP999 not found or not accessible",
    "Row 7: Personal contact number is required for employee EMP005",
    "Row 12: Personal email is required for employee EMP010",
    "Row 18: Invalid personal email format 'invalid-email' for employee EMP015",
    "Row 25: Present address is required for employee EMP020"
  ]
}
```

**Common Validation Errors:**
- "Employee {employee_id} not found or not accessible"
- "Personal contact number is required for employee {employee_id}"
- "Personal email is required for employee {employee_id}"
- "Present address is required for employee {employee_id}"
- "Permanent address is required for employee {employee_id}"
- "Invalid personal email format '{email}' for employee {employee_id}"
- "Invalid office email format '{email}' for employee {employee_id}"

**Error Responses:**
- `400 BAD_REQUEST`: No file provided, invalid file format, company_id missing, file processing error
- `404 NOT_FOUND`: Company not found

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching contact information (fetch_all, fetch_contact_info)
- `CREATE`: Creating new contact information records
- `UPDATE`: Updating contact information
- `DELETE`: Deleting contact information records
- `DOWNLOAD_TEMPLATE`: Downloading bulk upload template
- `BULK_UPLOAD`: Bulk uploading contact information

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeeContactInformation)
- Record ID (employee_id or 'all'/'bulk'/'template')
- Changes made (before/after for updates)
- For bulk uploads: total_rows, successful, failed counts
- Timestamp

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid file format, missing parameters
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Contact information or company not found


# Employee Medical History ViewSet Documentation

## Overview
ViewSet for managing employee medical history information including health conditions, allergies, medications, and emergency contacts. Supports CRUD operations for medical records.

## Endpoints

### Base URL: `api/employee/employee-medical-history/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch medical history for all employees within user's authorized scope.

**Permissions Required:**
- `restricted` with `view` permission

**Returns:**
```json
[
  {
    "employee_id": "EMP001",
    "chronic_diseases": "Diabetes Type 2, Hypertension",
    "allergies": "Penicillin, Peanuts",
    "current_medications": "Metformin 500mg, Lisinopril 10mg",
    "past_surgeries": "Appendectomy (2018)",
    "emergency_contact_name": "Jane Doe",
    "emergency_contact_relationship": "Spouse",
    "emergency_contact_phone": "+1234567890",
    "blood_type": "A+",
    "last_medical_checkup_date": "2024-06-15",
    "notes": "Annual checkup recommended"
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /{pk}/fetch-medical-history/
**Purpose:** Fetch medical history for a single employee by employee ID.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format (e.g., "EMP001")

**Returns:**
```json
{
  "employee_id": "EMP001",
  "chronic_diseases": "Diabetes Type 2, Hypertension",
  "allergies": "Penicillin, Peanuts",
  "current_medications": "Metformin 500mg, Lisinopril 10mg",
  "past_surgeries": "Appendectomy (2018)",
  "emergency_contact_name": "Jane Doe",
  "emergency_contact_relationship": "Spouse",
  "emergency_contact_phone": "+1234567890",
  "emergency_contact_alternative_phone": "+0987654321",
  "blood_type": "A+",
  "last_medical_checkup_date": "2024-06-15",
  "vaccination_records": "COVID-19 (Pfizer, 2023), Flu (2024)",
  "disabilities": "None",
  "health_insurance_provider": "Blue Cross Blue Shield",
  "health_insurance_policy_number": "BC123456789",
  "notes": "Annual checkup recommended, monitor blood sugar levels"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Medical history not found for employee

---

## 3. POST /create/
**Purpose:** Create medical history record for an employee.

**Permissions Required:**
- `employee-list` or `add-employee` with `create` or `update` permission

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "chronic_diseases": "Diabetes Type 2, Hypertension",
  "allergies": "Penicillin, Peanuts",
  "current_medications": "Metformin 500mg, Lisinopril 10mg",
  "past_surgeries": "Appendectomy (2018)",
  "emergency_contact_name": "Jane Doe",
  "emergency_contact_relationship": "Spouse",
  "emergency_contact_phone": "+1234567890",
  "emergency_contact_alternative_phone": "+0987654321",
  "blood_type": "A+",
  "last_medical_checkup_date": "2024-06-15",
  "vaccination_records": "COVID-19 (Pfizer, 2023), Flu (2024)",
  "disabilities": "None",
  "health_insurance_provider": "Blue Cross Blue Shield",
  "health_insurance_policy_number": "BC123456789",
  "notes": "Annual checkup recommended"
}
```

**Body Parameters:**

**Required:**
- `employee_id`: Employee ID - must exist in system

**Medical Information (Optional):**
- `chronic_diseases`: List of chronic medical conditions (text)
- `allergies`: Known allergies to medications, foods, etc. (text)
- `current_medications`: Current medications and dosages (text)
- `past_surgeries`: History of surgical procedures with dates (text)
- `blood_type`: Blood group (e.g., A+, B-, O+, AB-)
- `last_medical_checkup_date`: Date of last medical examination (YYYY-MM-DD)
- `vaccination_records`: List of vaccinations with dates (text)
- `disabilities`: Physical or mental disabilities if any (text)

**Emergency Contact (Optional):**
- `emergency_contact_name`: Name of emergency contact person
- `emergency_contact_relationship`: Relationship to employee (e.g., Spouse, Parent, Sibling)
- `emergency_contact_phone`: Primary contact number
- `emergency_contact_alternative_phone`: Alternative contact number

**Insurance Information (Optional):**
- `health_insurance_provider`: Name of health insurance company
- `health_insurance_policy_number`: Insurance policy/member number

**Additional:**
- `notes`: Any additional medical notes or remarks (text)

**Returns:**
```json
{
  "employee_id": "EMP001",
  "chronic_diseases": "Diabetes Type 2, Hypertension",
  "allergies": "Penicillin, Peanuts",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (invalid employee_id, invalid date format)

---

## 4. PUT /{pk}/update/
**Purpose:** Update medical history for an existing employee.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "current_medications": "Metformin 500mg, Lisinopril 10mg, Aspirin 81mg",
  "last_medical_checkup_date": "2025-01-15",
  "vaccination_records": "COVID-19 (Pfizer, 2023), Flu (2024), Flu (2025)",
  "notes": "Blood pressure under control, continue current medications"
}
```

**Process:**
1. Retrieves existing medical history
2. Validates updated data
3. Updates specified fields
4. Tracks changes between old and new data
5. Logs update action with change history

**Returns:**
```json
{
  "employee_id": "EMP001",
  "current_medications": "Metformin 500mg, Lisinopril 10mg, Aspirin 81mg",
  "last_medical_checkup_date": "2025-01-15",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Medical history not found

---

## 5. DELETE /{pk}/delete/
**Purpose:** Delete medical history record for an employee.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `404 NOT_FOUND`: Medical history not found

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching medical history (fetch_all, fetch_medical_history)
- `CREATE`: Creating new medical history records
- `UPDATE`: Updating medical history
- `DELETE`: Deleting medical history records

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeeMedicalHistory)
- Record ID (employee_id or 'all')
- Changes made (before/after for updates)
- Timestamp

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid date format
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Medical history or employee not found


# Employee Police Case Information ViewSet Documentation

## Overview
ViewSet for managing employee police case information including criminal records, pending cases, and legal matters. Supports CRUD operations for police case records.

## Endpoints

### Base URL: `api/employee/employee-police-case-info/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch police case information for all employees within user's authorized scope.

**Permissions Required:**
- `restricted` with `view` permission

**Returns:**
```json
[
  {
    "employee_id": "EMP001",
    "has_police_case": true,
    "case_type": "Civil",
    "case_number": "CIV-2023-12345",
    "case_description": "Property dispute case",
    "case_status": "Pending",
    "filing_date": "2023-06-15",
    "court_name": "District Court",
    "case_outcome": null,
    "notes": "Case hearing scheduled for next month"
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /{pk}/fetch-police-case-info/
**Purpose:** Fetch police case information for a single employee by employee ID.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format (e.g., "EMP001")

**Returns:**
```json
{
  "employee_id": "EMP001",
  "has_police_case": true,
  "case_type": "Criminal",
  "case_number": "CR-2023-98765",
  "case_description": "Traffic violation case",
  "case_status": "Closed",
  "filing_date": "2023-03-10",
  "resolution_date": "2023-08-20",
  "court_name": "Magistrate Court",
  "case_outcome": "Fine paid, case dismissed",
  "police_station": "Central Police Station",
  "investigating_officer": "Officer John Smith",
  "notes": "Case resolved, no further action required"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Police case information not found for employee

---

## 3. POST /create/
**Purpose:** Create police case information record for an employee.

**Permissions Required:**
- `employee-list` or `add-employee` with `create` or `update` permission

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "has_police_case": true,
  "case_type": "Civil",
  "case_number": "CIV-2023-12345",
  "case_description": "Property dispute case",
  "case_status": "Pending",
  "filing_date": "2023-06-15",
  "court_name": "District Court",
  "police_station": "Downtown Police Station",
  "investigating_officer": "Officer Jane Doe",
  "notes": "Case hearing scheduled"
}
```

**Body Parameters:**

**Required:**
- `employee_id`: Employee ID - must exist in system

**Case Information (Optional):**
- `has_police_case` (boolean): Indicates if employee has any police case
- `case_type`: Type of case (e.g., Criminal, Civil, Traffic)
- `case_number`: Official case/FIR number
- `case_description`: Brief description of the case (text)
- `case_status`: Current status (e.g., Pending, Under Investigation, Closed, Dismissed)
- `filing_date`: Date case was filed (YYYY-MM-DD)
- `resolution_date`: Date case was resolved (YYYY-MM-DD) - if applicable
- `court_name`: Name of the court handling the case
- `case_outcome`: Final outcome or verdict (text)
- `police_station`: Name of police station where case was filed
- `investigating_officer`: Name of investigating officer
- `notes`: Any additional notes or remarks (text)

**Returns:**
```json
{
  "employee_id": "EMP001",
  "has_police_case": true,
  "case_type": "Civil",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (invalid employee_id, invalid date format)

---

## 4. PUT /{pk}/update/
**Purpose:** Update police case information for an existing employee.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "case_status": "Closed",
  "resolution_date": "2024-01-15",
  "case_outcome": "Case dismissed, no charges filed",
  "notes": "All charges dropped, case closed"
}
```

**Process:**
1. Retrieves existing police case information
2. Validates updated data
3. Updates specified fields
4. Tracks changes between old and new data
5. Logs update action with change history

**Returns:**
```json
{
  "employee_id": "EMP001",
  "case_status": "Closed",
  "resolution_date": "2024-01-15",
  "case_outcome": "Case dismissed, no charges filed",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Police case information not found

---

## 5. DELETE /{pk}/delete/
**Purpose:** Delete police case information record for an employee.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `404 NOT_FOUND`: Police case information not found

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching police case information (fetch_all, fetch_police_case_info)
- `CREATE`: Creating new police case information records
- `UPDATE`: Updating police case information
- `DELETE`: Deleting police case information records

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeePoliceCaseInformation)
- Record ID (employee_id or 'all')
- Changes made (before/after for updates)
- Timestamp

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid date format
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Police case information or employee not found


# Employee Bank Information ViewSet Documentation

## Overview
ViewSet for managing employee bank account information including bank details, account numbers, and account types. Supports individual CRUD operations and bulk upload via Excel/CSV files.

## Endpoints

### Base URL: `api/employee/employee-bank-info/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch bank information for all employees within user's authorized scope.

**Permissions Required:**
- `restricted` with `view` permission

**Returns:**
```json
[
  {
    "employee_id": "EMP001",
    "bank_name": "Example Bank",
    "branch_name": "Main Branch",
    "bank_address": "123 Bank Street, City",
    "account_holder_name": "John Doe",
    "account_number": "1234567890",
    "account_type": "Salary"
  }
]
```

**Error Responses:**
- `401 UNAUTHORIZED`: Authentication required
- `403 FORBIDDEN`: Insufficient permissions

---

## 2. GET /{pk}/fetch-bank-info/
**Purpose:** Fetch bank information for a single employee by employee ID.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format (e.g., "EMP001")

**Returns:**
```json
{
  "employee_id": "EMP001",
  "bank_name": "Example Bank",
  "branch_name": "Main Branch",
  "bank_address": "123 Bank Street, City, State, 12345",
  "account_holder_name": "John Doe",
  "account_number": "1234567890",
  "account_type": "Salary",
  "routing_number": "123456789",
  "swift_code": "EXBKUS33",
  "ifsc_code": "EXBK0001234"
}
```

**Error Responses:**
- `404 NOT_FOUND`: Bank information not found for employee

---

## 3. POST /create/
**Purpose:** Create bank information record for an employee.

**Permissions Required:**
- `employee-list` or `add-employee` with `create` or `update` permission

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "bank_name": "Example Bank",
  "branch_name": "Main Branch",
  "bank_address": "123 Bank Street, City",
  "account_holder_name": "John Doe",
  "account_number": "1234567890",
  "account_type": "Salary",
  "routing_number": "123456789",
  "swift_code": "EXBKUS33",
  "ifsc_code": "EXBK0001234"
}
```

**Body Parameters:**
- `employee_id` (required): Employee ID - must exist in system
- `bank_name` (optional): Name of the bank
- `branch_name` (optional): Branch name
- `bank_address` (optional): Full bank branch address
- `account_holder_name` (optional): Name as per bank account
- `account_number` (optional): Bank account number
- `account_type` (optional): Type of account - Valid values: `Savings`, `Salary`, `Joint`, `Business`, `Corporate`, `NRI`, `Student`, `Zero Balance`, `Recurring Deposit`, `Current`, `Fixed Deposit`
- `routing_number` (optional): Bank routing number (US)
- `swift_code` (optional): SWIFT/BIC code for international transfers
- `ifsc_code` (optional): IFSC code (India)

**Returns:**
```json
{
  "employee_id": "EMP001",
  "bank_name": "Example Bank",
  "account_number": "1234567890",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (invalid employee_id, invalid account_type)

---

## 4. PUT /{pk}/update/
**Purpose:** Update bank information for an existing employee.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "bank_name": "New Bank",
  "branch_name": "Downtown Branch",
  "account_number": "9876543210",
  "account_type": "Current"
}
```

**Process:**
1. Retrieves existing bank information
2. Validates updated data
3. Updates specified fields
4. Tracks changes between old and new data
5. Logs update action with change history

**Returns:**
```json
{
  "employee_id": "EMP001",
  "bank_name": "New Bank",
  "account_number": "9876543210",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Bank information not found

---

## 5. DELETE /{pk}/delete/
**Purpose:** Delete bank information record for an employee.

**Permissions Required:**
- `restricted` with `view` permission

**URL Parameters:**
- `pk`: Employee ID (required) - String format

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `404 NOT_FOUND`: Bank information not found

---

## 6. GET /bank-bulk-template-download/
**Purpose:** Download Excel template for bulk bank information upload.

**Permissions Required:**
- `employee-list` with `create` permission

**Template Structure:**

**Headers (Row 1):**
- `employee_id`
- `bank_name`
- `branch_name`
- `bank_address`
- `account_holder_name`
- `account_number`
- `account_type`

**Sample Data (Row 2):**
- `EMP001`, `Sample Bank`, `Main Branch`, `Sample Address`, `John Doe`, `1234567890`, `Salary`

**Instructions (Row 4 onwards):**
- Account Type Options: `Savings`, `Salary`, `Joint`, `Business`, `Corporate`, `NRI`, `Student`, `Zero Balance`, `Recurring Deposit`, `Current`, `Fixed Deposit`

**Returns:**
- Excel file download with filename: `bank_information_template.xlsx`
- Content-Type: `application/vnd.openxmlformats-officedocument.spreadsheetml.sheet`

---

## 7. POST /bank-bulk-upload/
**Purpose:** Bulk upload employee bank information from CSV or Excel file.

**Permissions Required:**
- `employee-list` with `create` permission

**Query Parameters:**
- `comapny_id` (required): Company ID for employee filtering (Note: typo in parameter name - "comapny_id")

**Body (multipart/form-data):**
- `file`: CSV or Excel file (.csv, .xlsx, .xls) (required)

**Process:**

1. **File Validation:**
   - Validates company exists
   - Validates file format (CSV or Excel)
   - Loads file into DataFrame

2. **Data Cleaning:**
   - Removes comment rows (starting with #)
   - Removes empty rows (null employee_id)
   - Filters for active employees in specified company

3. **Per-Row Validation:**
   
   **Employee Validation:**
   - Employee must exist in company
   - Employee must have 'Active' status
   - Employee must be in user's accessible scope

   **Account Type Validation:**
   - Must be one of: `Savings`, `Salary`, `Joint`, `Business`, `Corporate`, `NRI`, `Student`, `Zero Balance`, `Recurring Deposit`, `Current`, `Fixed Deposit`
   - Defaults to `Salary` if not provided

4. **Record Creation/Update:**
   - Creates new record if doesn't exist
   - Updates existing record if already exists
   - Uses `get_or_create` for atomic operations

**CSV/Excel Format:**

**Columns:**
```
employee_id | bank_name | branch_name | bank_address | account_holder_name | account_number | account_type
```

**Example Rows:**
```
EMP001 | Example Bank | Main Branch | 123 Bank St | John Doe | 1234567890 | Salary
EMP002 | Another Bank | Downtown | 456 Bank Ave | Jane Smith | 0987654321 | Savings
```

**Returns:**
```json
{
  "total_rows": 50,
  "successful": 45,
  "failed": 5,
  "errors": [
    "Row 3: Employee EMP999 not found or not accessible",
    "Row 7: Invalid account type 'Premium' for employee EMP005"
  ]
}
```

**Common Validation Errors:**
- "Employee {employee_id} not found or not accessible"
- "Invalid account type '{account_type}' for employee {employee_id}"

**Error Responses:**
- `400 BAD_REQUEST`: No file provided, invalid file format, company_id missing, file processing error
- `404 NOT_FOUND`: Company not found (returns generic error message)

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching bank information (fetch_all, fetch_bank_info)
- `CREATE`: Creating new bank information records
- `UPDATE`: Updating bank information
- `DELETE`: Deleting bank information records
- `DOWNLOAD_TEMPLATE`: Downloading bulk upload template
- `BULK_UPLOAD`: Bulk uploading bank information

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeeBankInformation)
- Record ID (employee_id or 'all'/'bulk'/'template')
- Changes made (before/after for updates)
- For bulk uploads: total_rows, successful, failed counts
- Timestamp

---

## Account Types

**Available Account Types:**
- `Savings`: Savings account
- `Salary`: Salary account (default)
- `Joint`: Joint account
- `Business`: Business account
- `Corporate`: Corporate account
- `NRI`: Non-Resident Indian account
- `Student`: Student account
- `Zero Balance`: Zero balance account
- `Recurring Deposit`: RD account
- `Current`: Current account
- `Fixed Deposit`: FD account

---

## Scope Filtering

All operations are filtered by:
- **Company**: User's associated companies
- **Location**: User's associated locations

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, invalid file format, missing parameters
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Bank information or company not found


# Employee Emergency Contact Information ViewSet Documentation

## Overview
ViewSet for managing employee emergency contact information. Supports multiple emergency contacts per employee with CRUD operations. Each employee can have multiple emergency contact records.

## Endpoints

### Base URL: `api/employee/employee-emergency-contacts/`

---

## 1. GET /fetch-all/
**Purpose:** Fetch all emergency contact information for a specific employee.

**Permissions Required:**
- `employee-list` with `view` permission

**Query Parameters:**
- `employee_id` (required): Employee ID to fetch emergency contacts for

**Returns:**
```json
[
  {
    "id": 1,
    "employee_id": "EMP001",
    "contact_name": "Jane Doe",
    "relationship": "Spouse",
    "primary_phone": "+1234567890",
    "alternative_phone": "+0987654321",
    "email": "jane.doe@email.com",
    "address": "456 Home Street, City, State, 12345",
    "is_primary_contact": true
  },
  {
    "id": 2,
    "employee_id": "EMP001",
    "contact_name": "John Doe Sr.",
    "relationship": "Father",
    "primary_phone": "+1111111111",
    "alternative_phone": null,
    "email": "john.sr@email.com",
    "address": "789 Parent Street, City, State, 67890",
    "is_primary_contact": false
  }
]
```

**Special Response:**
If no emergency contacts exist for the employee:
```json
{
  "error": "No emergency contact information available for the employee EMP001 - John Doe"
}
```
Status: `200 OK`

**Error Responses:**
- `404 NOT_FOUND`: Employee not found

---

## 2. POST /create/
**Purpose:** Create emergency contact information for an employee.

**Permissions Required:**
- `employee-list` or `add-employee` with `create` or `update` permission

**Request Body:**
```json
{
  "employee_id": "EMP001",
  "contact_name": "Jane Doe",
  "relationship": "Spouse",
  "primary_phone": "+1234567890",
  "alternative_phone": "+0987654321",
  "email": "jane.doe@email.com",
  "address": "456 Home Street, City, State, 12345",
  "is_primary_contact": true
}
```

**Body Parameters:**
- `employee_id` (required): Employee ID - must exist in system
- `contact_name` (required): Name of emergency contact person
- `relationship` (required): Relationship to employee (e.g., Spouse, Parent, Sibling, Friend)
- `primary_phone` (required): Primary contact phone number
- `alternative_phone` (optional): Alternative contact phone number
- `email` (optional): Emergency contact's email address
- `address` (optional): Emergency contact's address
- `is_primary_contact` (optional): Boolean flag to mark as primary contact (default: false)

**Process:**
1. Validates employee exists
2. Creates emergency contact record linked to employee
3. Logs create action with contact ID

**Returns:**
```json
{
  "id": 1,
  "employee_id": "EMP001",
  "contact_name": "Jane Doe",
  "relationship": "Spouse",
  "primary_phone": "+1234567890",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors (missing required fields)
- `404 NOT_FOUND`: Employee not found

---

## 3. PUT /{pk}/update/
**Purpose:** Update an existing emergency contact record.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Emergency Contact ID (required) - Integer format (not employee_id)

**Request Body:**
```json
{
  "contact_name": "Jane Smith",
  "relationship": "Spouse",
  "primary_phone": "+1234567890",
  "alternative_phone": "+9999999999",
  "email": "jane.smith@newemail.com",
  "is_primary_contact": true
}
```

**Process:**
1. Retrieves existing emergency contact by ID
2. Validates updated data
3. Updates specified fields
4. Tracks changes between old and new data
5. Logs update action with change history

**Note:** The employee_id cannot be changed. The contact remains linked to the original employee.

**Returns:**
```json
{
  "id": 1,
  "employee_id": "EMP001",
  "contact_name": "Jane Smith",
  "primary_phone": "+1234567890",
  ...
}
```

**Error Responses:**
- `400 BAD_REQUEST`: Validation errors
- `404 NOT_FOUND`: Emergency contact not found

---

## 4. DELETE /{pk}/delete/
**Purpose:** Delete an emergency contact record.

**Permissions Required:**
- `employee-list` with `update` permission

**URL Parameters:**
- `pk`: Emergency Contact ID (required) - Integer format (not employee_id)

**Returns:**
- Status: `204 NO_CONTENT` (successful deletion)

**Error Responses:**
- `404 NOT_FOUND`: Emergency contact not found

---

## Key Features

### Multiple Contacts Per Employee:
- Each employee can have multiple emergency contact records
- Each contact has a unique ID (integer primary key)
- Contacts are linked to employee via employee_id foreign key

### Primary Contact Flag:
- `is_primary_contact` field marks the main emergency contact
- Useful for prioritizing who to contact first in emergencies
- Multiple contacts can have this flag (no unique constraint)

### URL Parameter Difference:
- **fetch_all**: Uses query parameter `employee_id` (string)
- **update/delete**: Uses URL path parameter `pk` (integer contact ID)

---

## Audit Logging

All endpoints implement audit logging through `AuditLogMixin`:

**Logged Actions:**
- `READ`: Fetching emergency contacts (fetch_all)
- `CREATE`: Creating new emergency contact records
- `UPDATE`: Updating emergency contact information
- `DELETE`: Deleting emergency contact records

**Log Information:**
- User who performed the action
- Action type
- Model name (EmployeeEmergencyContactInformation or EmployeeContactInformation)
- Record ID (emergency contact ID or 'all')
- Changes made (before/after for updates)
- Timestamp

**Note:** There's a logging inconsistency in fetch_all - logs as 'EmployeeContactInformation' instead of 'EmployeeEmergencyContactInformation'

---

## Common Error Codes

- `400 BAD_REQUEST`: Validation errors, missing required fields
- `401 UNAUTHORIZED`: Missing authentication
- `403 FORBIDDEN`: Insufficient permissions
- `404 NOT_FOUND`: Employee or emergency contact not found