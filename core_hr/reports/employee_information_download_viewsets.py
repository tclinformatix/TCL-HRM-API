import io
import datetime
from openpyxl import Workbook,load_workbook

from employee.models import *
from utils.date_conversion import DateConversion
from business_company.models import Company,CompanyDepartment,CompanyLocation,Designation
from rest_framework import viewsets, status
from rest_framework.decorators import action
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from django.http import HttpResponse
from audit.utils import AuditLogMixin
from manage_permissions.manage_permission_decorators import require_permission

class EmployeeAllInformationDownloadViewSet(AuditLogMixin, viewsets.ViewSet):
    
    permission_classes = [IsAuthenticated]
    
    """
    ViewSet for downloading all employee information.
    This class is responsible for handling requests to download employee data.
    """
    def get_queryset(self):
        return EmployeeBasicInformation.objects.select_related(
            'employee_company','employee_appointment_location','employee_working_location','employee_designation','employee_department'
        )
    
    @require_permission(['restricted'],['view'])
    @action(detail=False, methods=['get'])
    def download_employee_all_information(self, request):
        """
        Handle GET requests to download employee information.
        """
        company_pk = request.query_params.get('company_pk')
        if company_pk is None:
            return Response(
                data={'error': "Company information is missing in the request!"},
                status=status.HTTP_400_BAD_REQUEST
            )
        
        # Fetch the Company Object
        try:
            company_obj = Company.objects.get(pk=company_pk)
        except Company.DoesNotExist:
            return Response(
                data={'error': "Company does not exist."},
                status=status.HTTP_404_NOT_FOUND
            )
                    
        # Fetch all employees of the company
        employees = self.get_queryset().filter(employee_company=company_obj).order_by('employee_id')

        # If Employee Status is provided, filter employees by status
        employee_status = request.query_params.get('employee_status')
        if employee_status is not None:
            if employee_status not in ['Active', 'Inactive','On Leave', 'Resigned', 'Terminated', 'Retired']:
                return Response(
                    data={'error': "Invalid employee status to filter."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employees = employees.filter(employee_status=employee_status)
        
        # If company location is provided, filter employees by location
        location_code = request.query_params.get('location_code')
        if location_code is not None:
            # Fetch the location object
            try:
                location = CompanyLocation.objects.get(
                    company=company_obj, location_code=location_code
                )
            except CompanyLocation.DoesNotExist:
                return Response(
                    data={'error': "Invalid location to filter."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employees = employees.filter(employee_working_location=location)
        
        # If department code is provided, filter employees by department
        department_code=request.query_params.get('department_code')
        if department_code is not None:
            # Fetch the department object
            try:
                department = CompanyDepartment.objects.get(
                    company=company_obj, department_code=department_code
                )
            except CompanyDepartment.DoesNotExist:
                return Response(
                    data={'error': "Invalid department to filter."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employees = employees.filter(employee_department=department)
        
        # If designation code is provided, filter employees by designation
        designation_code = request.query_params.get('designation_code')
        if designation_code is not None:
            # Fetch the designation object
            try:
                designation = Designation.objects.get(
                    company=company_obj, designation_code=designation_code
                )
            except Designation.DoesNotExist:
                return Response(
                    data={'error': "Invalid designation to filter."},
                    status=status.HTTP_400_BAD_REQUEST
                )
            employees = employees.filter(employee_designation=designation)

        if not employees.exists():
            return Response(
                data={'error': "No employees found for the given filters."},
                status=status.HTTP_404_NOT_FOUND
            )
        
        # get employee personal informations
        employee_personal_informations = EmployeePersonalInformation.objects.filter(
            employee_id__in=employees
        ).select_related('employee_id')
                
        # Get employee Education Informations
        employee_education_informations = EmployeeEducationalInformation.objects.filter(
            employee_id__in=employees
        ).select_related('employee_id')
        
        # Get Employee Contact Informations
        employee_contact_informations = EmployeeContactInformation.objects.filter(
            employee_id__in=employees
        ).select_related('employee_id')
        
        # Get employee nationality informations
        employee_nationality_informations = EmployeeNationalityInformation.objects.filter(
            employee_id__in=employees
        ).select_related('employee_id')
        
        # Get employee work experience informations
        employee_work_experience_informations = EmployeeWorkExperience.objects.filter(
            employee_id__in=employees
        ).select_related('employee_id')
        
        # Get employee bank account informations
        employee_bank_account_informations = EmployeeBankInformation.objects.filter(
            employee_id__in=employees
        ).select_related('employee_id')

        # Get employee emergency contact informations
        employee_emergency_contact_informations = EmployeeEmergencyContactInformation.objects.filter(
            employee_id__in=employees
        ).select_related('employee_id')


        # Create workbook
        wb= Workbook()
        
        # 1) Employee Information sheet
        ws_employee_information = wb.active
        ws_employee_information.title = 'All Employee Informations'
        headers = [
            'Employee ID', 'Employee Full Name',
            'Department Name', 'Designation Name',
            'Appointment Location', 'Working Location',
            'Hiring Date', 'Joining Date', 'Employment Status'
        ]
        ws_employee_information.append(headers)
        
        for employee in employees:
            ws_employee_information.append([
                employee.employee_id,
                employee.employee_full_name(),
                employee.employee_department.name if employee.employee_department else '',
                employee.employee_designation.title if employee.employee_designation else '',
                employee.employee_appointment_location.name if employee.employee_appointment_location else '',
                employee.employee_working_location.name if employee.employee_working_location else '',
                DateConversion.convert_to_date(employee.employee_hiring_date) if employee.employee_hiring_date else '',
                DateConversion.convert_to_date(employee.employee_joining_date) if employee.employee_joining_date else '',
                employee.employee_status if employee.employee_status else ''
            ])
        
        if employee_personal_informations.exists():
            # 2) Employee Personal Information sheet
            ws_employee_personal_information = wb.create_sheet(title='Employee Personal Information')
            ws_employee_personal_information.append(
                [
                    'Employee ID', 'Gender','Father Name', 'Mother Name', 'Marital Status','Spouse Name',
                    'Date of Birth', 'Blood Group'
                ]
            )
            for employee_personal_info in employee_personal_informations:
                ws_employee_personal_information.append([
                    employee_personal_info.employee_id.employee_id,
                    employee_personal_info.employee_gender if employee_personal_info.employee_gender else '',
                    employee_personal_info.employee_fathers_name if employee_personal_info.employee_fathers_name else '',
                    employee_personal_info.employee_mothers_name if employee_personal_info.employee_mothers_name else '',
                    employee_personal_info.employee_marital_status if employee_personal_info.employee_marital_status else '',
                    employee_personal_info.employee_spouse_name if employee_personal_info.employee_spouse_name else '',
                    DateConversion.convert_to_date(employee_personal_info.employee_date_of_birth) if employee_personal_info.employee_date_of_birth else '',
                    employee_personal_info.employee_blood_group if employee_personal_info.employee_blood_group else ''
                ])
        
        if employee_contact_informations.exists():
            # 3) Employee Contact Information sheet
            ws_employee_contact_information = wb.create_sheet(title='Employee Contact Information')
            ws_employee_contact_information.append(
                [
     
                    'Employee ID', 'Personal Contact Number', 'Alternate Contact Number','Office Contact Number',
                    'Personal Email', 'Official Email', 'Present Address', 'Permanent Address'
                ]
            )
            for employee_contact_info in employee_contact_informations:
                ws_employee_contact_information.append([
                    employee_contact_info.employee_id.employee_id,
                    employee_contact_info.employee_personal_contact_no if employee_contact_info.employee_personal_contact_no else '',
                    employee_contact_info.employee_alternative_contact_no if employee_contact_info.employee_alternative_contact_no else '',
                    employee_contact_info.employee_office_contact_no if employee_contact_info.employee_office_contact_no else '',
                    employee_contact_info.employee_personal_email if employee_contact_info.employee_personal_email else '',
                    employee_contact_info.employee_office_email if employee_contact_info.employee_office_email else '',
                    employee_contact_info.employee_present_address if employee_contact_info.employee_present_address else '',
                    employee_contact_info.employee_permanent_address if employee_contact_info.employee_permanent_address else ''
                ])
        
        
        if employee_education_informations.exists():
            # 3) Employee Education Information sheet
            ws_employee_education_information = wb.create_sheet(title='Employee Education Information')
            ws_employee_education_information.append(
                [
                    'Employee ID', 'Highest Degree', 'Highest Achieving Institution Name', 'SSC Certificate','HSC Certificate','Diploma Certificate',
                    'Bachelor Degree Certificate', 'Master Degree Certificate', 'PhD Certificate'
                ]
            )
            for employee_education_info in employee_education_informations:
                ws_employee_education_information.append([
                    employee_education_info.employee_id.employee_id,
                    employee_education_info.employee_highest_achieved_degree if employee_education_info.employee_highest_achieved_degree else '',
                    employee_education_info.employee_highest_achieving_institution_name if employee_education_info.employee_highest_achieving_institution_name else '',
                    f"{request.get_host()}{employee_education_info.employee_ssc_certificate.url}" if employee_education_info.employee_ssc_certificate else '',
                    f"{request.get_host()}{employee_education_info.employee_hsc_certificate.url}" if employee_education_info.employee_hsc_certificate else '',
                    f"{request.get_host()}{employee_education_info.employee_diploma_certificate.url}" if employee_education_info.employee_diploma_certificate else '',
                    f"{request.get_host()}{employee_education_info.employee_bachelor_certificate.url}" if employee_education_info.employee_bachelor_certificate else '',
                    f"{request.get_host()}{employee_education_info.employee_master_certificate.url}" if employee_education_info.employee_master_certificate else '',
                    f"{request.get_host()}{employee_education_info.employee_phd_certificate.url}" if employee_education_info.employee_phd_certificate else ''
                ])
        
        if employee_work_experience_informations.exists():
            # 4) Employee Work Experience Information sheet
            ws_employee_work_experience_information = wb.create_sheet(title='Employee Work Experience Information')
            ws_employee_work_experience_information.append(
                [
                    'Employee ID', 'Previous Organization Name', 'Designation in Previous Organization', 'Joining Date', 'Leaving Date', 'Experience Certificate',
                ]
            )
            for employee_work_experience_info in employee_work_experience_informations:
                ws_employee_work_experience_information.append([
                    employee_work_experience_info.employee_id.employee_id,
                    employee_work_experience_info.employee_previous_organization_name if employee_work_experience_info.employee_previous_organization_name else '',
                    employee_work_experience_info.employee_previous_organization_designation if employee_work_experience_info.employee_previous_organization_designation else '',
                    DateConversion.convert_to_date(employee_work_experience_info.employee_previous_organization_joining_date) if employee_work_experience_info.employee_previous_organization_joining_date else '',
                    DateConversion.convert_to_date(employee_work_experience_info.employee_previous_organization_leaving_date) if employee_work_experience_info.employee_previous_organization_leaving_date else '',
                    f"{request.get_host()}{employee_work_experience_info.employee_previous_organization_experience_certificate.url}" if employee_work_experience_info.employee_previous_organization_experience_certificate else '',
                ])
        
        if employee_bank_account_informations.exists():
            # 5) Employee Bank Account Information sheet
            ws_employee_bank_account_information = wb.create_sheet(title='Employee Bank Account Information')
            ws_employee_bank_account_information.append(
                [
                    'Employee ID', 'Bank Name','Branch Name', 'Bank Address',
                    'Account Holder Name', 'Account Number', 'Account Type'
                ]
            )
            for employee_bank_account_info in employee_bank_account_informations:
                ws_employee_bank_account_information.append([
                    employee_bank_account_info.employee_id.employee_id,
                    employee_bank_account_info.bank_name if employee_bank_account_info.bank_name else '',
                    employee_bank_account_info.branch_name if employee_bank_account_info.branch_name else '',
                    employee_bank_account_info.bank_address if employee_bank_account_info.bank_address else '',
                    employee_bank_account_info.account_holder_name if employee_bank_account_info.account_holder_name else '',
                    employee_bank_account_info.account_number if employee_bank_account_info.account_number else '',
                    employee_bank_account_info.account_type if employee_bank_account_info.account_type else ''
                ])
        
        if employee_emergency_contact_informations.exists():
            # 6) Employee Emergency Contact Information sheet
            ws_employee_emergency_contact_information = wb.create_sheet(title='Employee Emergency Contact Information')
            ws_employee_emergency_contact_information.append(
                [
                    'Employee ID', 'Contact Name', 'Relationship', 'Contact Number', 'Address'
                ]
            )
            for employee_emergency_contact_info in employee_emergency_contact_informations:
                ws_employee_emergency_contact_information.append([
                    employee_emergency_contact_info.employee_id.employee_id,
                    employee_emergency_contact_info.employee_emergency_contact_name if employee_emergency_contact_info.employee_emergency_contact_name else '',
                    employee_emergency_contact_info.employee_emergency_contact_relationship if employee_emergency_contact_info.employee_emergency_contact_relationship else '',
                    employee_emergency_contact_info.employee_emergency_contact_no if employee_emergency_contact_info.employee_emergency_contact_no else '',
                    employee_emergency_contact_info.employee_emergency_contact_address if employee_emergency_contact_info.employee_emergency_contact_address else ''
                ])

        if employee_bank_account_informations.exists():
            # 7) Employee Nationality Information sheet
            ws_employee_nationality_information = wb.create_sheet(title='Employee Nationality Information')
            ws_employee_nationality_information.append(
                [
                    'Employee ID','Nationality','National ID Number','National ID',
                    'Passport Number', 'Passport', 'Social Security Number','Other Document'
                ]
            )
            for employee_nationality_info in employee_nationality_informations:
                ws_employee_nationality_information.append([
                        employee_nationality_info.employee_id.employee_id,
                        employee_nationality_info.employee_nationality if employee_nationality_info.employee_nationality else '',
                        employee_nationality_info.employee_national_id if employee_nationality_info.employee_national_id else '',
                        f"{request.get_host()}{employee_nationality_info.employee_national_id_scanned_copy.url}" if employee_nationality_info.employee_national_id_scanned_copy else '',
                        employee_nationality_info.employee_passport_number if employee_nationality_info.employee_passport_number else '',
                        f"{request.get_host()}{employee_nationality_info.employee_passport_scanned_copy.url}" if employee_nationality_info.employee_passport_scanned_copy else '',
                        employee_nationality_info.employe_ssn if employee_nationality_info.employe_ssn else '',
                        f"{request.ge_host()}{employee_nationality_info.employee_other_nationality_document.url}" if employee_nationality_info.employee_other_nationality_document else ''
                    ])
                
        # Save in-memory buffer
        output = io.BytesIO()
        wb.save(output)
        output.seek(0)
        
        filename = f"Employee Information - {company_obj.name} - {datetime.datetime.now().date()}.xlsx"
        
        response=HttpResponse(output,content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

        response['Content-Disposition'] = f'attachment; filename="{filename}"'

        return response
        
        
        
        
        
        
            
        
        
        
        
        
        
        
        