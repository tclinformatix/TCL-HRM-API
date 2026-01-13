import io
from datetime import datetime
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, PatternFill

from ..models import (
    EmployeeBasicInformation,
    EmployeePersonalInformation,
    EmployeeContactInformation,
    EmployeeBankInformation
)
from utils.date_conversion import DateConversion
from business_company.models import Company, CompanyDepartment, CompanyLocation, Designation
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.http import HttpResponse
from audit.utils import AuditLogMixin
from django.db import transaction
import logging
from django.contrib.auth import get_user_model
import re
from service_leave_management.models import EmployeeLeaveBalance,CompanyLeavePolicy
from django.utils import timezone
from service_payroll.models import SalaryStructure,EmployeeSalaryStructure
from manage_permissions.manage_permission_decorators import require_permission


User = get_user_model()
logger = logging.getLogger(__name__)


class BulkEmployeeAddViewset(AuditLogMixin, viewsets.ViewSet):
    '''ViewSet for uploading and managing bulk employee add option with all related information'''
    
    permission_classes = [IsAuthenticated]
    
    def get_queryset(self):
        return EmployeeBasicInformation.objects.select_related(
            'employee_company', 'employee_appointment_location', 
            'employee_working_location', 'employee_designation', 'employee_department'
        )
    
    @require_permission(['employee-list'],['create'])
    @action(detail=False, methods=['get'])
    def download_template_file(self, request):
        try:
            company_pk = request.query_params.get('company_pk')
            if company_pk is None:
                return Response(
                    data={'error': "Company information is missing in the request!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            # Fetch the Company Object
            company_obj = Company.objects.get(pk=company_pk)
            
            # Fetch All Designations of the Company
            all_company_designations = Designation.objects.filter(
                company=company_obj
            ).values('title', 'designation_code', 'department__name', 'department__location__name')
            
            # Fetch all departments
            all_company_departments = CompanyDepartment.objects.filter(
                company=company_obj
            ).values('name', 'department_code', 'location__name')
            
            # Fetch all locations
            all_company_location = CompanyLocation.objects.filter(
                company=company_obj
            ).values('name', 'location_code')
            
            # Create workbook
            wb = Workbook()
            
            # ==================== 1) MAIN TEMPLATE SHEET ====================
            ws = wb.active
            ws.title = 'Template - Bulk Employee Add'
            
            # Define all headers
            headers = [
                'S/N',
                # Basic Information (Required)
                'Employee ID*', 'First Name', 'Middle Name', 'Last Name',
                'Department Code*', 'Designation Code*',
                'Appointment Location Code*', 'Working Location Code*',
                'Hiring Date*', 'Joining Date*',
                
                # Personal Information (Conditional - see instructions)
                'Gender', 'Fathers Name', 'Mothers Name',
                'Marital Status', 'Spouse Name', 'Blood Group', 'Religion',
                'Date of Birth',
                
                # Contact Information (Conditional - see instructions)
                'Personal Contact', 'Alternative Contact', 'Office Contact',
                'Personal Email', 'Office Email',
                'Present Address', 'Permanent Address',
                
                # Bank Information (Optional)
                'Bank Name', 'Branch Name', 'Bank Address',
                'Account Holder Name', 'Account Number', 'Account Type',

                # Salary Structure Information (Conditional - see instructions)
                'Salary Structure ID', 'Effective From', 
                'Custom Base Salary', 'Custom Hourly Rate'
            ]
            
            # Add headers with formatting
            ws.append(headers)
            
            # Define color fills for different sections
            required_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
            personal_fill = PatternFill(start_color="FFD966", end_color="FFD966", fill_type="solid")
            contact_fill = PatternFill(start_color="F4B183", end_color="F4B183", fill_type="solid")
            optional_fill = PatternFill(start_color="92D050", end_color="92D050", fill_type="solid")
            salary_fill = PatternFill(start_color="9DC3E6", end_color="9DC3E6", fill_type="solid")
            header_font = Font(bold=True, color="000000")
            
            # Apply color coding to headers
            # S/N and Basic Info (Required) - Dark Green
            for col_idx in range(1, 12):  # Columns A to K
                ws.cell(1, col_idx).fill = required_fill
                ws.cell(1, col_idx).font = header_font
            
            # Personal Info (Conditional) - Yellow
            for col_idx in range(12, 19):  # Columns L to R
                ws.cell(1, col_idx).fill = personal_fill
                ws.cell(1, col_idx).font = header_font
            
            # Contact Info (Conditional) - Orange
            for col_idx in range(19, 26):  # Columns S to Y
                ws.cell(1, col_idx).fill = contact_fill
                ws.cell(1, col_idx).font = header_font
            
            # Bank Info (Optional) - Light Green
            for col_idx in range(26, 32):  # Columns Z to AE
                ws.cell(1, col_idx).fill = optional_fill
                ws.cell(1, col_idx).font = header_font
            
            # Salary Structure Info (Conditional) - Light Blue
            for col_idx in range(32, 36):  # Columns AF to AI
                ws.cell(1, col_idx).fill = salary_fill
                ws.cell(1, col_idx).font = header_font
            
            # Add sample data row
            sample_data = [
                '1',
                # Basic Info
                'EMP001', 'John', 'Michael', 'Doe',
                'DEPT001', 'DES001',
                'LOC001', 'LOC001',
                '2024-01-15', '2024-01-20',
                
                # Personal Info
                'male', 'John Doe Sr.', 'Jane Doe',
                'Single', '', 'A+','Islam',
                '1990-01-15',
                
                # Contact Info
                '+1234567890', '+0987654321', '+1111111111',
                'john.doe@email.com', 'john.doe@company.com',
                '123 Main St, City, State, 12345', '456 Home St, Hometown, State, 67890',
                
                # Bank Info
                'Sample Bank', 'Main Branch', '123 Bank Street, City',
                'John Doe', '1234567890', 'Salary',

                # Salary Structure
                'SS001', '2024-01-20', '50000', ''
            ]
            ws.append(sample_data)
            
            # Add instructions with enhanced conditional rules
            ws.append([])
            ws.append(['INSTRUCTIONS & VALIDATION RULES'])
            ws.append([])
            
            ws.append(['COLOR CODING LEGEND:'])
            ws.append([])
            ws.append(['DARK GREEN - REQUIRED FIELDS (Must always be filled)'])
            ws.append(['   • Employee ID, First Name, Department Code, Designation Code'])
            ws.append(['   • Appointment Location Code, Working Location Code'])
            ws.append(['   • Hiring Date, Joining Date'])
            ws.append([])
            
            ws.append(['YELLOW - PERSONAL INFORMATION (Conditional Required)'])
            ws.append(['   • If you fill ANY personal field, these 3 fields become REQUIRED:'])
            ws.append(['     - Fathers Name'])
            ws.append(['     - Mothers Name'])
            ws.append(['     - Date of Birth'])
            ws.append(['   • Other fields (Gender, Marital Status, Spouse Name, Blood Group, Religion) are optional'])
            ws.append(['   • You can leave the entire section blank'])
            ws.append([])
            
            ws.append(['ORANGE - CONTACT INFORMATION (Conditional Required)'])
            ws.append(['   • If you fill ANY contact field, these 4 fields become REQUIRED:'])
            ws.append(['     - Personal Contact'])
            ws.append(['     - Personal Email'])
            ws.append(['     - Present Address'])
            ws.append(['     - Permanent Address'])
            ws.append(['   • Other fields (Alternative Contact, Office Contact, Office Email) are optional'])
            ws.append(['   • You can leave the entire section blank'])
            ws.append([])
            
            ws.append(['LIGHT GREEN - BANK INFORMATION (Fully Optional)'])
            ws.append(['   • All bank fields are independent and optional'])
            ws.append(['   • Fill any or all fields as needed'])
            ws.append(['   • No conditional requirements'])
            ws.append([])
            
            ws.append(['LIGHT BLUE - SALARY STRUCTURE (Conditional Required)'])
            ws.append(['   • If Salary Structure ID is provided:'])
            ws.append(['     - Effective From date is REQUIRED'])
            ws.append(['     - Either Custom Base Salary OR Custom Hourly Rate (NOT BOTH)'])
            ws.append(['     - Both custom fields can be left blank to use structure defaults'])
            ws.append(['   • If Salary Structure ID is blank, all other salary fields are ignored'])
            ws.append([])
            

            ws.append(['GENERAL RULES'])
            ws.append([])
            ws.append(['Date Format: YYYY-MM-DD (e.g., 2024-01-15)'])
            ws.append([])
            ws.append(['Choice Fields: Use exact values from "Choice Fields Reference" sheet'])
            ws.append(['   • Gender: male, female, other'])
            ws.append(['   • Marital Status: Single, Married, Divorced, Widowed'])
            ws.append(['   • Blood Group: A+, A-, B+, B-, O+, O-, AB+, AB-'])
            ws.append(['   • Religion: Islam, Hinduism, Christian, Buddhism'])
            ws.append(['   • Account Type: Salary, Savings, Current'])
            ws.append([])
            ws.append(['Reference Sheets: Use codes from respective reference sheets'])
            ws.append(['   • Department Code → "Departments Reference" sheet'])
            ws.append(['   • Designation Code → "Designations Reference" sheet'])
            ws.append(['   • Location Codes → "Locations Reference" sheet'])
            ws.append(['   • Salary Structure ID → "Salary Structures Reference" sheet'])
            ws.append([])
            ws.append(['Email Validation: Must be valid email format (example@domain.com)'])
            ws.append([])
            ws.append(['IMPORTANT NOTES:'])
            ws.append(['   • Fields marked with asterisk (*) are always REQUIRED'])
            ws.append(['   • Empty rows and instruction rows are automatically skipped'])
            ws.append(['   • If employee ID already exists, record will be UPDATED'])
            ws.append(['   • If employee ID is new, a new record will be CREATED'])
            ws.append(['   • Default password for new employees: {company_prefix}@{employee_id}'])
            ws.append([])
            
            # ==================== 2) DESIGNATIONS REFERENCE SHEET ====================
            ws_desig = wb.create_sheet('Designations Reference')
            ws_desig.append(['Designation Code', 'Title', 'Department Name', 'Location Name'])
            for d in all_company_designations:
                ws_desig.append([
                    d['designation_code'], 
                    d['title'], 
                    d['department__name'], 
                    d['department__location__name']
                ])
            
            # Format header
            for cell in ws_desig[1]:
                cell.fill = required_fill
                cell.font = header_font
            
            # ==================== 3) DEPARTMENTS REFERENCE SHEET ====================
            ws_dept = wb.create_sheet('Departments Reference')
            ws_dept.append(['Department Code', 'Name', 'Location Name'])
            for d in all_company_departments:
                ws_dept.append([d['department_code'], d['name'], d['location__name']])
            
            for cell in ws_dept[1]:
                cell.fill = required_fill
                cell.font = header_font
            
            # ==================== 4) LOCATIONS REFERENCE SHEET ====================
            ws_location = wb.create_sheet('Locations Reference')
            ws_location.append(['Location Code', 'Name'])
            for d in all_company_location:
                ws_location.append([d['location_code'], d['name']])
            
            for cell in ws_location[1]:
                cell.fill = required_fill
                cell.font = header_font
            
            # ==================== 5) CHOICE FIELDS REFERENCE SHEET ====================
            ws_choices = wb.create_sheet('Choice Fields Reference')
            
            # Gender options
            ws_choices.append(['GENDER OPTIONS'])
            for choice in EmployeePersonalInformation.GENDER_CHOICE_LIST:
                ws_choices.append([choice[0]])
            ws_choices.append([])
            
            # Marital Status options
            ws_choices.append(['MARITAL STATUS OPTIONS'])
            for choice in EmployeePersonalInformation.MARITAL_STATUS_CHOICE_LIST:
                ws_choices.append([choice[0]])
            ws_choices.append([])
            
            # Blood Group options
            ws_choices.append(['BLOOD GROUP OPTIONS'])
            for choice in EmployeePersonalInformation.BLOOD_GROUP_CHOICE_LIST:
                ws_choices.append([choice[0]])
            ws_choices.append([])

            #Religion Choices
            ws_choices.append(['RELIGION OPTIONS'])
            for choice in EmployeePersonalInformation.RELIGION_LIST:
                ws_choices.append([choice[0]])
            ws_choices.append([])
            
            # Account Type options
            ws_choices.append(['ACCOUNT TYPE OPTIONS'])
            for choice in EmployeeBankInformation.ACCOUNT_TYPE:
                ws_choices.append([choice[0]])
            
            # Format headers in choice fields sheet
            choice_header_fill = PatternFill(start_color="00B050", end_color="00B050", fill_type="solid")
            for row in ws_choices.iter_rows():
                if row[0].value and 'OPTIONS' in str(row[0].value):
                    row[0].fill = choice_header_fill
                    row[0].font = Font(bold=True, color="FFFFFF")

            # ==================== 6) SALARY STRUCTURES REFERENCE SHEET ====================
            ws_salary = wb.create_sheet('Salary Structures Reference')
            ws_salary.append(['Salary Structure ID', 'Structure Name', 'Salary Grade', 'Base Salary', 'Hourly Rate'])

            # Fetch all salary structures for the company
            all_salary_structures = SalaryStructure.objects.filter(
                company=company_obj, is_active=True
            ).select_related('salary_grade')

            for ss in all_salary_structures:
                ws_salary.append([
                    ss.id,  # Use ID as reference
                    ss.structure_name,
                    ss.salary_grade.grade_name if ss.salary_grade else '',
                    str(ss.base_salary) if ss.base_salary else '',
                    str(ss.hourly_rate) if ss.hourly_rate else ''
                ])

            for cell in ws_salary[1]:
                cell.fill = required_fill
                cell.font = header_font
            
            # Adjust column widths for better readability
            ws.column_dimensions['A'].width = 6
            for col_idx in range(2, 36):
                ws.column_dimensions[ws.cell(1, col_idx).column_letter].width = 22
            
            # Save in-memory buffer
            output = io.BytesIO()
            wb.save(output)
            output.seek(0)
            
            filename = f"{company_obj.name.replace(' ', '_')}_bulk_employee_template.xlsx"
            
            response = HttpResponse(
                output,
                content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
            )
            response['Content-Disposition'] = f'attachment; filename="{filename}"'
            
            self.log_action(
                request=request,
                action='DOWNLOAD',
                operation='TEMPLATE_DOWNLOAD',
                model_name='EmployeeBasicInformation',
                record_id=company_pk
            )
            
            return response
            
        except Company.DoesNotExist:
            return Response(
                {"error": "Company not found"}, 
                status=status.HTTP_404_NOT_FOUND
            )
        except Exception as e:
            logger.error(f"Error generating template: {str(e)}")
            return Response(
                {"error": f"Error generating template: {str(e)}"}, 
                status=status.HTTP_400_BAD_REQUEST
            )
    
    @require_permission(['employee-list'],['create'])
    @action(detail=False, methods=['post'])
    def bulk_add_employee(self, request):
        try:
            company_pk = request.data.get('company_pk')
            file_obj = request.FILES.get('file')
            
            if not company_pk:
                return Response(
                    {'error': 'company_pk is required'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            if not file_obj:
                return Response(
                    {'error': 'Excel file is required'}, 
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            try:
                company = Company.objects.get(pk=company_pk)
            except Company.DoesNotExist:
                return Response(
                    {'error': 'Company not found'}, 
                    status=status.HTTP_404_NOT_FOUND
                )
            
            # Load workbook
            wb = load_workbook(filename=io.BytesIO(file_obj.read()), data_only=True)
            
            try:
                ws = wb['Template - Bulk Employee Add']
            except KeyError:
                return Response(
                    data={'error': "Template sheet 'Employee Bulk Upload' not found!"},
                    status=status.HTTP_400_BAD_REQUEST
                )
            
            employees_to_create = []
            employees_to_update = []
            personal_info_to_create = []
            personal_info_to_update = []
            contact_info_to_create = []
            contact_info_to_update = []
            bank_info_to_create = []
            bank_info_to_update = []
            salary_structure_to_create = [] 
            salary_structure_to_update = []
            
            created_employee_ids = []
            updated_employee_ids = []
            errors = []
            success_count = 0
            
            # Email validation pattern
            email_pattern = r'^[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}$'
            
            # Get valid choice values
            gender_choices = [choice[0] for choice in EmployeePersonalInformation.GENDER_CHOICE_LIST]
            marital_status_choices = [choice[0] for choice in EmployeePersonalInformation.MARITAL_STATUS_CHOICE_LIST]
            blood_group_choices = [choice[0] for choice in EmployeePersonalInformation.BLOOD_GROUP_CHOICE_LIST]
            religion_choices = [choice[0] for choice in EmployeePersonalInformation.RELIGION_LIST]
            account_type_choices = [choice[0] for choice in EmployeeBankInformation.ACCOUNT_TYPE]

            # Process rows (skip header and sample)
            for index, row in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
                # Skip empty rows and instruction rows
                
                try:
                    # ========== BASIC INFORMATION (REQUIRED) ==========
                    employee_id = str(row[1]).strip() if row[1] else None 
                    employee_first_name = str(row[2]).strip() if row[2] else None  
                    employee_middle_name = str(row[3]).strip() if row[3] else None  
                    employee_last_name = str(row[4]).strip() if row[4] else None  
                    department_code = str(row[5]).strip() if row[5] else None  
                    designation_code = str(row[6]).strip() if row[6] else None  
                    appointment_location_code = str(row[7]).strip() if row[7] else None  
                    working_location_code = str(row[8]).strip() if row[8] else None  
                    employee_hiring_date = row[9] 
                    employee_joining_date = row[10]  

                    # ========== PERSONAL INFORMATION (OPTIONAL) ==========
                    gender = str(row[11]).strip().lower() if row[11] else None  
                    fathers_name = str(row[12]).strip() if row[12] else None 
                    mothers_name = str(row[13]).strip() if row[13] else None  
                    marital_status = str(row[14]).strip() if row[14] else None  
                    spouse_name = str(row[15]).strip() if row[15] else None 
                    blood_group = str(row[16]).strip() if row[16] else None  
                    religion = str(row[17]).strip() if row[17] else None 
                    date_of_birth = row[18]  

                    # ========== CONTACT INFORMATION (OPTIONAL) ==========
                    personal_contact = str(row[19]).strip() if row[19] else None  
                    alternative_contact = str(row[20]).strip() if row[20] else None  
                    office_contact = str(row[21]).strip() if row[21] else None  
                    personal_email = str(row[22]).strip() if row[22] else 'hr@tcl-bd.com'  
                    office_email = str(row[23]).strip() if row[23] else None  
                    present_address = str(row[24]).strip() if row[24] else None  
                    permanent_address = str(row[25]).strip() if row[25] else None  

                    # ========== BANK INFORMATION (OPTIONAL) ==========
                    bank_name = str(row[26]).strip() if row[26] else None  
                    branch_name = str(row[27]).strip() if row[27] else None  
                    bank_address = str(row[28]).strip() if row[28] else None  
                    account_holder_name = str(row[29]).strip() if row[29] else None  
                    account_number = str(row[30]).strip() if row[30] else None  
                    account_type = str(row[31]).strip() if row[31] else None  

                    # ========== SALARY STRUCTURE INFORMATION (OPTIONAL) ========== 
                    salary_structure_id = str(row[32]).strip() if row[32] else None  
                    effective_from = row[33]  
                    custom_base_salary = row[34]  
                    custom_hourly_rate = row[35]
                    
                    # ========== VALIDATE REQUIRED BASIC FIELDS ==========
                    if not all([employee_id, department_code, designation_code, 
                               working_location_code, appointment_location_code]):
                        errors.append(
                            f"Row {index}: Missing required fields (Employee ID, Department, "
                            f"Designation, Locations)"
                        )
                        continue
                    
                    # Check if employee already exists
                    employee_exists = EmployeeBasicInformation.objects.filter(employee_id=employee_id).exists()
                    
                    # ========== LOOKUP RELATED OBJECTS ==========
                    try:
                        department = CompanyDepartment.objects.get(
                            company=company, department_code=department_code
                        )
                        designation = Designation.objects.get(
                            company=company, designation_code=designation_code
                        )
                        appointment_loc = CompanyLocation.objects.get(
                            company=company, location_code=appointment_location_code
                        )
                        working_loc = CompanyLocation.objects.get(
                            company=company, location_code=working_location_code
                        )
                    except CompanyDepartment.DoesNotExist:
                        errors.append(f"Row {index}: Department '{department_code}' not found")
                        continue
                    except Designation.DoesNotExist:
                        errors.append(f"Row {index}: Designation '{designation_code}' not found")
                        continue
                    except CompanyLocation.DoesNotExist:
                        errors.append(f"Row {index}: Invalid location code")
                        continue
                    
                    # ========== PARSE DATES ==========
                    try:
                        hiring_date = DateConversion.convert_to_date(employee_hiring_date)
                        joining_date = DateConversion.convert_to_date(employee_joining_date)
                    except (ValueError, TypeError):
                        errors.append(
                            f"Row {index}: Invalid date format. Use YYYY-MM-DD"
                        )
                        continue
                    
                    # ========== CREATE BASIC EMPLOYEE OBJECT ==========
                    if not employee_exists:
                        employee = EmployeeBasicInformation(
                            employee_id=employee_id,
                            employee_first_name=employee_first_name,
                            employee_middle_name=employee_middle_name,
                            employee_last_name=employee_last_name,
                            employee_department=department,
                            employee_designation=designation,
                            employee_appointment_location=appointment_loc,
                            employee_working_location=working_loc,
                            employee_hiring_date=hiring_date,
                            employee_joining_date=joining_date,
                            employee_company=company
                        )
                        employees_to_create.append(employee)
                    else:
                        continue
                        # Update existing employee
                        existing_employee = EmployeeBasicInformation.objects.get(employee_id=employee_id)
                        existing_employee.employee_first_name = employee_first_name
                        existing_employee.employee_middle_name = employee_middle_name
                        existing_employee.employee_last_name = employee_last_name
                        existing_employee.employee_department = department
                        existing_employee.employee_designation = designation
                        existing_employee.employee_appointment_location = appointment_loc
                        existing_employee.employee_working_location = working_loc
                        existing_employee.employee_hiring_date = hiring_date
                        existing_employee.employee_joining_date = joining_date
                        existing_employee.save()
                    
                    # ========== PROCESS PERSONAL INFORMATION (IF PROVIDED) ==========
                    has_personal_info = any([
                        fathers_name, mothers_name, date_of_birth
                    ])
                    
                    if has_personal_info:
                        # Validate choice fields
                        if gender and gender not in gender_choices:
                            errors.append(
                                f"Row {index}: Invalid gender '{gender}'. "
                                f"Valid options: {', '.join(gender_choices)}"
                            )
                            continue
                        
                        if marital_status and marital_status not in marital_status_choices:
                            errors.append(
                                f"Row {index}: Invalid marital status '{marital_status}'"
                            )
                            continue
                        
                        if blood_group and blood_group not in blood_group_choices:
                            errors.append(
                                f"Row {index}: Invalid blood group '{blood_group}'"
                            )
                            continue

                        if religion and religion not in religion_choices:
                            errors.append(
                                f"Row {index}: Invalid Religion '{religion}'"
                            )
                            continue
                        
                        # Validate required personal fields if any personal info is provided
                        if not all([fathers_name, mothers_name, date_of_birth]):
                            errors.append(
                                f"Row {index}: If providing personal info, Father's Name, "
                                f"Mother's Name, and Date of Birth are required"
                            )
                            continue
                        
                        # Parse date of birth
                        try:
                            dob = DateConversion.convert_to_date(date_of_birth)
                        except (ValueError, TypeError):
                            errors.append(
                                f"Row {index}: Invalid date of birth format"
                            )
                            continue
                        
                        personal_data = {
                            'employee_id': employee_id,
                            'employee_gender': gender or 'male',
                            'employee_fathers_name': fathers_name,
                            'employee_mothers_name': mothers_name,
                            'employee_marital_status': marital_status or 'Single',
                            'employee_spouse_name': spouse_name if marital_status == 'Married' else None,
                            'employee_blood_group': blood_group or None,
                            'employee_religion':religion,
                            'employee_date_of_birth': dob
                        }
                        if employee_exists:
                            personal_info_to_update.append(personal_data)
                        else:
                            personal_info_to_create.append(personal_data)
                    
                    # ========== PROCESS CONTACT INFORMATION (IF PROVIDED) ==========
                    has_contact_info = any([
                        personal_contact, personal_email, present_address, permanent_address
                    ])
                    
                    if has_contact_info:
                        # Validate required contact fields
                        if not all([personal_contact, personal_email, present_address, permanent_address]):
                            errors.append(
                                f"Row {index}: If providing contact info, Personal Contact, "
                                f"Personal Email, Present Address, and Permanent Address are required"
                            )
                            continue
                        
                        # Validate email formats
                        if not re.match(email_pattern, personal_email):
                            errors.append(
                                f"Row {index}: Invalid personal email format '{personal_email}'"
                            )
                            continue
                        
                        if office_email and not re.match(email_pattern, office_email):
                            errors.append(
                                f"Row {index}: Invalid office email format '{office_email}'"
                            )
                            continue
                        
                        contact_data = {
                            'employee_id': employee_id,
                            'employee_personal_contact_no': personal_contact,
                            'employee_alternative_contact_no': alternative_contact,
                            'employee_office_contact_no': office_contact,
                            'employee_personal_email': personal_email,
                            'employee_office_email': office_email,
                            'employee_present_address': present_address,
                            'employee_permanent_address': permanent_address
                        }
                        
                        if employee_exists:
                            contact_info_to_update.append(contact_data)
                        else:
                            contact_info_to_create.append(contact_data)
                    
                    # ========== PROCESS BANK INFORMATION (IF PROVIDED) ==========
                    has_bank_info = any([
                        bank_name, account_number, account_holder_name
                    ])
                    
                    if has_bank_info:
                        # Validate account type
                        if account_type and account_type not in account_type_choices:
                            errors.append(
                                f"Row {index}: Invalid account type '{account_type}'"
                            )
                            continue
                        
                        bank_data = {
                            'employee_id': employee_id,
                            'bank_name': bank_name,
                            'branch_name': branch_name,
                            'bank_address': bank_address,
                            'account_holder_name': account_holder_name,
                            'account_number': account_number,
                            'account_type': account_type or 'Salary'
                        }
                        
                        if employee_exists:
                            bank_info_to_update.append(bank_data)
                        else:
                            bank_info_to_create.append(bank_data)

                    # ========== PROCESS SALARY STRUCTURE (IF PROVIDED) ==========

                    has_salary_structure = salary_structure_id is not None

                    if has_salary_structure:
                        # Validate that exactly one salary field is provided
                        has_custom_base = custom_base_salary and float(custom_base_salary) > 0
                        has_custom_hourly = custom_hourly_rate and float(custom_hourly_rate) > 0
                        
                        if has_custom_base and has_custom_hourly:
                            errors.append(
                                f"Row {index}: Cannot provide both Custom Base Salary and Custom Hourly Rate"
                            )
                            continue
                        
                        # Validate salary structure exists
                        try:
                            salary_structure = SalaryStructure.objects.get(
                                id=salary_structure_id, company=company, is_active=True
                            )
                        except SalaryStructure.DoesNotExist:
                            errors.append(
                                f"Row {index}: Salary Structure '{salary_structure_id}' not found"
                            )
                            continue
                        
                        # Validate effective_from date
                        if not effective_from:
                            errors.append(
                                f"Row {index}: Effective From date is required for salary structure"
                            )
                            continue
                        
                        try:
                            effective_from_date = DateConversion.convert_to_date(effective_from)
                        except (ValueError, TypeError):
                            errors.append(
                                f"Row {index}: Invalid Effective From date format"
                            )
                            continue
                        
                        salary_data = {
                            'employee_id': employee_id,
                            'salary_structure': salary_structure,
                            'effective_from': effective_from_date,
                            'custom_base_salary': float(custom_base_salary) if has_custom_base else None,
                            'custom_hourly_rate': float(custom_hourly_rate) if has_custom_hourly else None
                        }
                        
                        if employee_exists:
                            salary_structure_to_update.append(salary_data)
                        else:
                            salary_structure_to_create.append(salary_data)
                    
                    success_count += 1
                    if employee_exists:
                        updated_employee_ids.append(employee_id)
                    else:
                        created_employee_ids.append(employee_id)
                    
                except Exception as row_error:
                    errors.append(f"Row {index}: {str(row_error)}")
                    continue
            
            # ========== BULK CREATE ALL RECORDS ==========
            if employees_to_create or updated_employee_ids:
                with transaction.atomic():
                    # Create employees
                    if employees_to_create:
                        created_employees = EmployeeBasicInformation.objects.bulk_create(
                            employees_to_create
                        )
                    
                        # Create users for employees
                        users_to_create = []
                        company_leave_policies = CompanyLeavePolicy.objects.filter(company=company,is_active=True).exclude(include_earned_leave=True)
                        for employee in created_employees:
                            if not User.objects.filter(username=employee.employee_id).exists():
                                user = User(
                                    username=employee.employee_id,
                                    employee_profile=employee,
                                    is_active=True,
                                    is_verified=True
                                )
                                pre_fix = employee.employee_company.employee_id_prefix
                                user.set_password(f"{pre_fix}@{employee.employee_id}")
                                users_to_create.append(user)

                            #employee leave balance creation
                            for _ in company_leave_policies:
                                balance = EmployeeLeaveBalance.objects.create(
                                    employee = employee,
                                    year = timezone.now().year,
                                    leave_policy = _,
                                    total_used_days = 0,
                                    leave_balance = _.leave_days_per_year
                                )
                                balance.save()
                        
                        if users_to_create:
                            User.objects.bulk_create(users_to_create)
                    
                    # Create personal information
                    if personal_info_to_create:
                        personal_objects = []
                        for info in personal_info_to_create:
                            emp = EmployeeBasicInformation.objects.get(
                                employee_id=info['employee_id']
                            )
                            info['employee_id'] = emp
                            personal_objects.append(EmployeePersonalInformation(**info))
                        
                        EmployeePersonalInformation.objects.bulk_create(personal_objects)

                    if personal_info_to_update:
                        for info in personal_info_to_update:
                            emp = EmployeeBasicInformation.objects.get(
                                employee_id=info['employee_id']
                            )
                            EmployeePersonalInformation.objects.update_or_create(
                                employee_id=emp,
                                defaults={
                                    'employee_gender': info['employee_gender'],
                                    'employee_fathers_name': info['employee_fathers_name'],
                                    'employee_mothers_name': info['employee_mothers_name'],
                                    'employee_marital_status': info['employee_marital_status'],
                                    'employee_spouse_name': info['employee_spouse_name'],
                                    'employee_blood_group': info['employee_blood_group'],
                                    'employee_religion': info['employee_religion'],
                                    'employee_date_of_birth': info['employee_date_of_birth']
                                }
                            )
                    
                    # Create contact information
                    if contact_info_to_create:
                        contact_objects = []
                        for info in contact_info_to_create:
                            emp = EmployeeBasicInformation.objects.get(
                                employee_id=info['employee_id']
                            )
                            info['employee_id'] = emp
                            contact_objects.append(EmployeeContactInformation(**info))
                        
                        EmployeeContactInformation.objects.bulk_create(contact_objects)

                    if contact_info_to_update:
                        for info in contact_info_to_update:
                            emp = EmployeeBasicInformation.objects.get(
                                employee_id=info['employee_id']
                            )
                            EmployeeContactInformation.objects.update_or_create(
                                employee_id=emp,
                                defaults={
                                    'employee_personal_contact_no': info['employee_personal_contact_no'],
                                    'employee_alternative_contact_no': info['employee_alternative_contact_no'],
                                    'employee_office_contact_no': info['employee_office_contact_no'],
                                    'employee_personal_email': info['employee_personal_email'],
                                    'employee_office_email': info['employee_office_email'],
                                    'employee_present_address': info['employee_present_address'],
                                    'employee_permanent_address': info['employee_permanent_address']
                                }
                            )
                    
                    # Create bank information
                    if bank_info_to_create:
                        bank_objects = []
                        for info in bank_info_to_create:
                            emp = EmployeeBasicInformation.objects.get(
                                employee_id=info['employee_id']
                            )
                            info['employee_id'] = emp
                            bank_objects.append(EmployeeBankInformation(**info))
                        
                        EmployeeBankInformation.objects.bulk_create(bank_objects)

                    if bank_info_to_update:
                        for info in bank_info_to_update:
                            emp = EmployeeBasicInformation.objects.get(
                                employee_id=info['employee_id']
                            )
                            EmployeeBankInformation.objects.update_or_create(
                                employee_id=emp,
                                defaults={
                                    'bank_name': info['bank_name'],
                                    'branch_name': info['branch_name'],
                                    'bank_address': info['bank_address'],
                                    'account_holder_name': info['account_holder_name'],
                                    'account_number': info['account_number'],
                                    'account_type': info['account_type']
                                }
                            )

                    if salary_structure_to_create:
                        salary_assignment_objects = []
                        for info in salary_structure_to_create:
                            emp = EmployeeBasicInformation.objects.get(
                                employee_id=info['employee_id']
                            )
                            salary_assignment_objects.append(EmployeeSalaryStructure(
                                employee=emp,
                                salary_structure=info['salary_structure'],
                                effective_from=info['effective_from'],
                                custom_base_salary=info['custom_base_salary'],
                                custom_hourly_rate=info['custom_hourly_rate'],
                                is_active=True
                            ))
                        
                        EmployeeSalaryStructure.objects.bulk_create(salary_assignment_objects)

                    if salary_structure_to_update:
                        for info in salary_structure_to_update:
                            emp = EmployeeBasicInformation.objects.get(
                                employee_id=info['employee_id']
                            )
                            
                            try:
                                existing_salary = EmployeeSalaryStructure.objects.get(employee=emp)
                                # Update existing record
                                existing_salary.salary_structure = info['salary_structure']
                                existing_salary.effective_from = info['effective_from']
                                existing_salary.custom_base_salary = info['custom_base_salary']
                                existing_salary.custom_hourly_rate = info['custom_hourly_rate']
                                existing_salary.is_active = True
                                existing_salary.effective_to = None 
                                existing_salary.save()
                            except EmployeeSalaryStructure.DoesNotExist:
                                # Create new record if doesn't exist
                                EmployeeSalaryStructure.objects.create(
                                    employee=emp,
                                    salary_structure=info['salary_structure'],
                                    effective_from=info['effective_from'],
                                    custom_base_salary=info['custom_base_salary'],
                                    custom_hourly_rate=info['custom_hourly_rate'],
                                    is_active=True
                                )
                    
                    # Log the action
                    self.log_action(
                        request=request,
                        action='CREATE_UPDATE',
                        operation='BULK_EMPLOYEE_UPLOAD',
                        model_name='EmployeeBasicInformation',
                        record_id=created_employee_ids + updated_employee_ids,
                        changes={
                            'total_employees_created': len(employees_to_create),
                            'total_employees_updated': len(updated_employee_ids),
                            'with_personal_info': len(personal_info_to_create),
                            'with_contact_info': len(contact_info_to_create),
                            'with_bank_info': len(bank_info_to_create)
                        }
                    )
            
            # ========== PREPARE RESPONSE ==========
            response_data = {
                'success': True,
                'summary': {
                    'total_processed': success_count,
                    'employees_created': len(employees_to_create),
                    'employees_updated': len(updated_employee_ids),  
                    'personal_info_created': len(personal_info_to_create),
                    'personal_info_updated': len(personal_info_to_update),  
                    'contact_info_created': len(contact_info_to_create),
                    'contact_info_updated': len(contact_info_to_update),  
                    'bank_info_created': len(bank_info_to_create),
                    'bank_info_updated': len(bank_info_to_update),  
                    'salary_structures_assigned': len(salary_structure_to_create),
                    'salary_structures_updated': len(salary_structure_to_update),  
                    'errors_count': len(errors)
                },
                'created_employee_ids': created_employee_ids,
                'updated_employee_ids': updated_employee_ids,  
                'errors': errors
            }
            
            response_status = status.HTTP_201_CREATED
            if errors:
                response_status = status.HTTP_207_MULTI_STATUS
            
            return Response(response_data, status=response_status)
            
        except Exception as e:
            logger.error(f"Bulk upload error: {str(e)}")
            return Response(
                {"error": f"Error processing file: {str(e)}"}, 
                status=status.HTTP_400_BAD_REQUEST
            )